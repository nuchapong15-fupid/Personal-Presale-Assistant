"""
=============================================================
 Presale Manager - LINE Bot + AI Verification + Query Agent
=============================================================
 Stack  : FastAPI + LINE Messaging API + Anthropic Claude
 Flow A : LINE Message → Webhook → AI Extract & Verify
          → Confirm with User → POST to Platform API
 Flow B : LINE Question → Query Agent → Fetch from API
          → Claude Summarize → Reply to LINE
 Author : Presale Manager Bot
=============================================================
"""

import os
import json
import httpx
import uvicorn
from datetime import datetime
from fastapi import FastAPI, Request, HTTPException, Header
from linebot import LineBotApi, WebhookHandler
from linebot.exceptions import InvalidSignatureError
from linebot.models import (
    MessageEvent, TextMessage, TextSendMessage,
    TemplateSendMessage, ConfirmTemplate, MessageAction,
    FlexSendMessage
)
from ai_agent import PresaleVerifyAgent
from query_agent import PresaleQueryAgent
import user_auth as auth_module

# ── Configuration (load from .env) ──────────────────────────
LINE_CHANNEL_SECRET       = os.getenv("LINE_CHANNEL_SECRET", "YOUR_SECRET")
LINE_CHANNEL_ACCESS_TOKEN = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "YOUR_TOKEN")
PRESALE_PLATFORM_URL      = os.getenv("PRESALE_PLATFORM_URL", "http://localhost:8000/api")
PLATFORM_API_KEY          = os.getenv("PLATFORM_API_KEY", "")

# ── Init ─────────────────────────────────────────────────────
app          = FastAPI(title="Presale LINE Bot — Multi-Account")
line_bot     = LineBotApi(LINE_CHANNEL_ACCESS_TOKEN)
handler      = WebhookHandler(LINE_CHANNEL_SECRET)
ai_agent     = PresaleVerifyAgent()
query_agent  = PresaleQueryAgent()

# ── In-memory conversation state ─────────────────────────────
# Structure: { user_id: { stage, data, missing_fields } }
conversation_states: dict = {}


# ── Helper: get per-user API headers ─────────────────────────
def user_headers(line_user_id: str) -> dict:
    """Get Authorization header using the user's own API key."""
    api_key = auth_module.get_api_key(line_user_id) or PLATFORM_API_KEY
    return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}


# ============================================================
# WEBHOOK ENDPOINT
# ============================================================
@app.post("/webhook")
async def webhook(request: Request, x_line_signature: str = Header(None)):
    """Receive all events from LINE platform."""
    body = await request.body()
    try:
        handler.handle(body.decode("utf-8"), x_line_signature)
    except InvalidSignatureError:
        raise HTTPException(status_code=400, detail="Invalid LINE signature")
    return {"status": "ok"}


# ============================================================
# MESSAGE EVENT HANDLER
# ============================================================
@handler.add(MessageEvent, message=TextMessage)
def handle_message(event: MessageEvent):
    user_id = event.source.user_id
    text    = event.message.text.strip()
    state   = conversation_states.get(user_id, {"stage": "idle", "data": {}})

    # ── Stage Router ─────────────────────────────────────────

    # ① Registration flow (highest priority for unregistered users)
    reg_state = auth_module.get_reg_state(user_id)
    if reg_state:
        handle_registration_step(user_id, text)
        return

    # ② First-time user — start registration
    if not auth_module.is_registered(user_id):
        handle_first_time_user(user_id, event)
        return

    # ③ Update last-active timestamp
    auth_module.update_last_active(user_id)

    # ④ Special commands
    if text.lower() in ["/new", "new project", "โปรเจคใหม่", "new"]:
        handle_new_project_command(user_id, state)

    elif text.lower() in ["/help", "help", "ช่วย", "คำสั่ง"]:
        reply_text(event, build_help_message(user_id))

    elif text.lower() in ["/whoami", "/me", "ฉันคือใคร"]:
        handle_whoami(user_id)

    elif text.lower().startswith("/admin") and auth_module.is_admin(user_id):
        handle_admin_command(user_id, text)

    # ⑤ Active conversation states
    elif state["stage"] == "collecting":
        handle_collecting_stage(user_id, text, state)

    elif state["stage"] == "confirming":
        handle_confirm_stage(user_id, text, state)

    # ⑥ Idle — query or new project
    elif state["stage"] == "idle":
        if query_agent.is_query(text):
            handle_query(user_id, text)
        elif ai_agent.looks_like_project(text):
            handle_new_project_from_text(user_id, text, state)
        else:
            reply_text(event, build_help_message(user_id))
    else:
        reply_text(event, "พิมพ์ /help เพื่อดูคำสั่งทั้งหมด 📋")


# ============================================================
# REGISTRATION HANDLERS
# ============================================================

def handle_first_time_user(line_user_id: str, event):
    """Welcome new user and start registration flow."""
    try:
        profile = line_bot.get_profile(line_user_id)
        display_name = profile.display_name
    except Exception:
        display_name = "คุณ"

    auth_module.start_registration(line_user_id, display_name)
    send_message(line_user_id,
        f"👋 สวัสดีครับ {display_name}!\n\n"
        "ยินดีต้อนรับสู่ระบบ Presale Manager Bot 🤖\n\n"
        "กรุณาลงทะเบียนก่อนใช้งาน\n"
        "📝 กรุณาพิมพ์ชื่อ-นามสกุลของคุณ:"
    )


def handle_registration_step(line_user_id: str, text: str):
    """Process each registration step."""
    if text.lower() in ["/cancel", "ยกเลิก"]:
        auth_module.cancel_registration(line_user_id)
        send_message(line_user_id, "❌ ยกเลิกการลงทะเบียน พิมพ์ข้อความใดก็ได้เพื่อเริ่มใหม่")
        return

    result = auth_module.advance_reg(line_user_id, text)
    send_message(line_user_id, result["message"])


def handle_whoami(line_user_id: str):
    """Show current user's account info."""
    user = auth_module.get_user_by_line_id(line_user_id)
    if not user:
        send_message(line_user_id, "❌ ยังไม่ได้ลงทะเบียน พิมพ์อะไรก็ได้เพื่อเริ่มลงทะเบียน")
        return
    role_label = "👑 Admin (Presale Manager)" if user["role"] == "admin" \
                 else "👥 Team Member" if user["role"] == "team_member" \
                 else "👤 User"
    send_message(line_user_id,
        f"👤 ข้อมูลบัญชีของคุณ\n\n"
        f"ชื่อ  : {user['full_name']}\n"
        f"ทีม   : {user['team']}\n"
        f"Role  : {role_label}\n"
        f"ID    : {user['id']}\n"
        f"สมัคร : {user['created_at'][:10]}"
    )


def handle_admin_command(line_user_id: str, text: str):
    """Handle /admin subcommands (admin only)."""
    parts = text.split()
    if len(parts) < 2:
        send_message(line_user_id,
            "👑 Admin Commands:\n"
            "/admin users — ดู user ทั้งหมด\n"
            "/admin role <line_id> <role> — เปลี่ยน role\n"
            "  roles: admin | user | team_member"
        )
        return

    sub = parts[1].lower()

    if sub == "users":
        users = auth_module.get_all_users()
        if not users:
            send_message(line_user_id, "ยังไม่มี user ลงทะเบียน")
            return
        lines = ["👥 Users ทั้งหมด:\n"]
        for u in users:
            icon = "👑" if u["role"] == "admin" else "👤"
            lines.append(f"{icon} {u['full_name']} ({u['team']}) — {u['role']}")
        send_message(line_user_id, "\n".join(lines))

    elif sub == "role" and len(parts) == 4:
        target_id, new_role = parts[2], parts[3]
        ok = auth_module.update_user_role(target_id, new_role, by_admin_id=line_user_id)
        send_message(line_user_id,
            f"✅ เปลี่ยน role สำเร็จ" if ok else "❌ ไม่พบ user หรือ role ไม่ถูกต้อง"
        )


# ============================================================
# QUERY HANDLER — ตอบคำถามเกี่ยวกับโปรเจค
# ============================================================

def handle_query(user_id: str, question: str):
    """
    User ถามคำถามเกี่ยวกับโปรเจค — ใช้ per-user API key
    เพื่อให้ data ที่ได้กลับมาถูก filter ตาม scope ของ user นั้น
    """
    send_message(user_id, "🔍 กำลังค้นหาข้อมูล...")
    # Pass user's API key so query_agent fetches only their data
    api_key = auth_module.get_api_key(user_id) or PLATFORM_API_KEY
    answer = query_agent.answer(question, api_key=api_key)
    send_message(user_id, answer)


# ============================================================
# STAGE HANDLERS
# ============================================================

def handle_new_project_command(user_id: str, state: dict):
    """User typed /new — start fresh collection."""
    conversation_states[user_id] = {"stage": "collecting", "data": {}, "missing_fields": []}
    send_message(user_id,
        "📥 *บันทึกโปรเจคใหม่*\n\n"
        "ส่งรายละเอียดโปรเจคมาได้เลย เช่น:\n\n"
        "```\nชื่อโปรเจค: Network Upgrade - SCG\n"
        "ลูกค้า: SCG Chemicals\n"
        "Sales: สมชาย\n"
        "มูลค่า: 4.5M THB\n"
        "Deadline: 30 เม.ย.\n"
        "Requirement: อัพเกรด network 3 อาคาร\n```\n\n"
        "หรือจะส่งเป็นข้อความธรรมดาก็ได้ AI จะช่วย extract ให้ 🤖"
    )


def handle_new_project_from_text(user_id: str, text: str, state: dict):
    """User sent a message that looks like a project — auto-extract."""
    send_message(user_id, "🤖 กำลังวิเคราะห์ข้อมูลโปรเจค...")
    extracted, missing = ai_agent.extract_project_data(text)

    conversation_states[user_id] = {
        "stage": "confirming" if not missing else "collecting",
        "data": extracted,
        "missing_fields": missing,
        "raw_text": text
    }

    if missing:
        ask_missing_fields(user_id, extracted, missing)
    else:
        ask_for_confirmation(user_id, extracted)


def handle_collecting_stage(user_id: str, text: str, state: dict):
    """User providing additional info for missing fields."""
    # Ask AI to extract from the follow-up answer
    updated_data, still_missing = ai_agent.fill_missing_fields(
        state["data"],
        state["missing_fields"],
        text
    )
    state["data"] = updated_data
    state["missing_fields"] = still_missing
    conversation_states[user_id] = state

    if still_missing:
        ask_missing_fields(user_id, updated_data, still_missing)
    else:
        state["stage"] = "confirming"
        conversation_states[user_id] = state
        ask_for_confirmation(user_id, updated_data)


def handle_confirm_stage(user_id: str, text: str, state: dict):
    """User confirmed or rejected the project data."""
    if text.lower() in ["ยืนยัน", "confirm", "yes", "ใช่", "ok", "save"]:
        save_to_platform(user_id, state["data"])
    elif text.lower() in ["ยกเลิก", "cancel", "no", "ไม่", "แก้ไข", "edit"]:
        send_message(user_id, "❌ ยกเลิกแล้ว พิมพ์ /new เพื่อเริ่มใหม่")
        conversation_states[user_id] = {"stage": "idle", "data": {}}
    else:
        send_message(user_id, "กรุณาตอบ *ยืนยัน* หรือ *ยกเลิก* ครับ")


# ============================================================
# HELPER: ASK MISSING FIELDS
# ============================================================
def ask_missing_fields(user_id: str, data: dict, missing: list):
    field_labels = {
        "name":     "ชื่อโปรเจค",
        "customer": "ชื่อลูกค้า",
        "value":    "มูลค่าโปรเจค (THB)",
        "deadline": "Deadline / วันส่ง Proposal",
        "sales":    "ชื่อ Sales",
        "phase":    "Phase ปัจจุบัน",
        "desc":     "รายละเอียด Requirement"
    }
    extracted_summary = format_project_summary(data)
    missing_labels    = [f"• {field_labels.get(f, f)}" for f in missing]

    send_message(user_id,
        f"✅ ข้อมูลที่ได้:\n{extracted_summary}\n\n"
        f"⚠️ ยังขาดข้อมูล:\n" + "\n".join(missing_labels) +
        "\n\nกรุณาส่งข้อมูลที่ขาดมาเพิ่มเติมครับ"
    )


# ============================================================
# HELPER: CONFIRM MESSAGE WITH FLEX CARD
# ============================================================
def ask_for_confirmation(user_id: str, data: dict):
    summary = format_project_summary(data)
    send_message(user_id,
        f"📋 *สรุปข้อมูลโปรเจค*\n\n{summary}\n\n"
        "✅ ถูกต้องหรือไม่? ตอบ *ยืนยัน* หรือ *ยกเลิก*"
    )


# ============================================================
# HELPER: SAVE TO PLATFORM API
# ============================================================
def save_to_platform(user_id: str, data: dict):
    """POST verified project data using caller's own API key (auto-sets owner)."""
    send_message(user_id, "⏳ กำลังบันทึกข้อมูลเข้าระบบ...")

    payload = {
        "name":             data.get("name", "Untitled"),
        "customer":         data.get("customer", ""),
        "sales":            data.get("sales", ""),
        "partner":          data.get("partner", ""),
        "source":           "IM / Chat",
        "sourceRef":        data.get("source_ref", "LINE Bot"),
        "receivedDate":     datetime.today().strftime("%Y-%m-%d"),
        "loggedBy":         user_id,
        "desc":             data.get("desc", ""),
        "value":            data.get("value", 0),
        "currency":         data.get("currency", "THB"),
        "prob":             data.get("prob", 30),
        "phase":            data.get("phase", "Lead / Inquiry"),
        "status":           "Active",
        "proposalDeadline": data.get("deadline", ""),
        "decisionDate":     data.get("decision_date", ""),
        "goLive":           data.get("go_live", ""),
    }

    try:
        response = httpx.post(
            f"{PRESALE_PLATFORM_URL}/projects",
            json=payload,
            headers=user_headers(user_id),   # ← per-user key
            timeout=10.0
        )
        response.raise_for_status()

        project_id = response.json().get("id", "—")
        send_message(user_id,
            f"✅ *บันทึกสำเร็จ!*\n\n"
            f"🆔 Project ID: `{project_id}`\n"
            f"📌 {data.get('name')}\n"
            f"🏢 {data.get('customer')}\n"
            f"📊 Phase: {data.get('phase', 'Lead / Inquiry')}\n\n"
            "ดูโปรเจคทั้งหมดได้ที่ Presale Tracker 📋"
        )

    except httpx.HTTPError as e:
        send_message(user_id,
            f"❌ เกิดข้อผิดพลาดในการบันทึก\n{str(e)}\n\n"
            "กรุณาลองใหม่หรือติดต่อ admin"
        )
    finally:
        conversation_states[user_id] = {"stage": "idle", "data": {}}


# ============================================================
# UTILITIES
# ============================================================
def send_message(user_id: str, text: str):
    line_bot.push_message(user_id, TextSendMessage(text=text))


def reply_text(event, text: str):
    line_bot.reply_message(event.reply_token, TextSendMessage(text=text))


def format_project_summary(data: dict) -> str:
    lines = [
        f"📌 ชื่อโปรเจค : {data.get('name', '—')}",
        f"🏢 ลูกค้า     : {data.get('customer', '—')}",
        f"👤 Sales      : {data.get('sales', '—')}",
        f"🤝 Partner    : {data.get('partner', '—')}",
        f"💰 มูลค่า     : {data.get('value', '—')} {data.get('currency','THB')}",
        f"📊 Phase      : {data.get('phase', 'Lead / Inquiry')}",
        f"🎯 Win Prob.  : {data.get('prob', 30)}%",
        f"📅 Deadline   : {data.get('deadline', '—')}",
        f"📝 Requirement: {str(data.get('desc','—'))[:100]}{'...' if len(str(data.get('desc','')))>100 else ''}",
    ]
    return "\n".join(lines)


def build_help_message(line_user_id: str) -> str:
    """Build help message tailored to user's role."""
    base = (
        "👋 Presale Bot — คำสั่งทั้งหมด\n\n"
        "📥 บันทึกโปรเจค:\n"
        "• /new — เริ่มบันทึกโปรเจคใหม่\n"
        "• ส่งรายละเอียดโปรเจคมาเลย AI extract อัตโนมัติ\n\n"
        "🔍 ถามข้อมูล (พิมพ์ตรงๆ ได้เลย):\n"
        "• \"สรุปโปรเจค SCG\"\n"
        "• \"deadline ใกล้มาโปรเจคไหนบ้าง\"\n"
        "• \"pipeline ทั้งหมดเท่าไหร่\"\n"
        "• \"win probability สูงสุด 3 อันดับ\"\n\n"
        "👤 บัญชี:\n"
        "• /whoami — ดูข้อมูลบัญชีตัวเอง\n"
        "• /help — แสดงคำสั่งทั้งหมด"
    )
    if auth_module.is_admin(line_user_id):
        base += (
            "\n\n👑 Admin Commands:\n"
            "• /admin users — ดู user ทั้งหมด\n"
            "• /admin role <line_id> <role> — เปลี่ยน role"
        )
    return base

# Keep backward-compat alias
HELP_MESSAGE = "พิมพ์ /help เพื่อดูคำสั่งทั้งหมด"


# ============================================================
# HEALTH CHECK
# ============================================================
@app.get("/health")
def health():
    return {"status": "ok", "service": "Presale LINE Bot", "time": datetime.utcnow().isoformat()}


# ============================================================
# RUN
# ============================================================
if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8080, reload=True)
