"""
=============================================================
 Multi-Account User Auth Module
=============================================================
 จัดการ User Accounts สำหรับระบบ Multi-Account:
   - Map LINE userId → internal account
   - Role-Based Access: admin / user / team_member
   - User registration flow ผ่าน LINE
   - Token generation สำหรับ Platform API calls

 Roles:
   admin       — เห็นและจัดการโปรเจคทุกคน (Presale Manager)
   user        — เห็นเฉพาะโปรเจคของตัวเอง
   team_member — เห็นโปรเจคใน team เดียวกัน
=============================================================
"""

import os
import json
import uuid
import hashlib
import hmac
from datetime import datetime
from pathlib import Path

USERS_FILE = Path(os.getenv("USERS_DB_PATH", "users_db.json"))
ADMIN_LINE_IDS = set(os.getenv("ADMIN_LINE_IDS", "").split(","))  # comma-separated LINE userIds

# ── Roles ────────────────────────────────────────────────────
ROLE_ADMIN       = "admin"
ROLE_USER        = "user"
ROLE_TEAM_MEMBER = "team_member"


# ============================================================
# USER STORE
# ============================================================

def _load_users() -> dict:
    """Load users database from JSON file."""
    if USERS_FILE.exists():
        return json.loads(USERS_FILE.read_text(encoding="utf-8"))
    return {}   # { line_user_id: user_record }


def _save_users(users: dict):
    USERS_FILE.write_text(json.dumps(users, ensure_ascii=False, indent=2), encoding="utf-8")


# ============================================================
# USER LOOKUP
# ============================================================

def get_user_by_line_id(line_user_id: str) -> dict | None:
    """Get user account by LINE userId. Returns None if not registered."""
    users = _load_users()
    return users.get(line_user_id)


def get_all_users() -> list:
    """Get all user accounts (admin use only)."""
    users = _load_users()
    return list(users.values())


def is_registered(line_user_id: str) -> bool:
    return get_user_by_line_id(line_user_id) is not None


def is_admin(line_user_id: str) -> bool:
    """Check if user has admin role."""
    # Hardcoded admin list from env (bootstrap)
    if line_user_id in ADMIN_LINE_IDS:
        return True
    user = get_user_by_line_id(line_user_id)
    return user is not None and user.get("role") == ROLE_ADMIN


# ============================================================
# USER REGISTRATION
# ============================================================

def register_user(
    line_user_id: str,
    display_name: str,
    full_name: str,
    team: str,
    role: str = ROLE_USER
) -> dict:
    """
    Register a new user account.
    Called after user completes registration flow in LINE.
    """
    users = _load_users()

    # Auto-promote if in ADMIN_LINE_IDS env
    if line_user_id in ADMIN_LINE_IDS:
        role = ROLE_ADMIN

    user = {
        "id":            str(uuid.uuid4())[:8],
        "line_user_id":  line_user_id,
        "display_name":  display_name,   # from LINE profile
        "full_name":     full_name,       # user-provided
        "team":          team,
        "role":          role,
        "api_key":       _generate_api_key(line_user_id),
        "created_at":    datetime.utcnow().isoformat(),
        "last_active":   datetime.utcnow().isoformat(),
        "project_count": 0,
    }

    users[line_user_id] = user
    _save_users(users)
    return user


def update_last_active(line_user_id: str):
    users = _load_users()
    if line_user_id in users:
        users[line_user_id]["last_active"] = datetime.utcnow().isoformat()
        _save_users(users)


def update_user_role(line_user_id: str, new_role: str, by_admin_id: str) -> bool:
    """Admin can change user roles."""
    if not is_admin(by_admin_id):
        return False
    users = _load_users()
    if line_user_id not in users:
        return False
    users[line_user_id]["role"] = new_role
    _save_users(users)
    return True


# ============================================================
# API KEY MANAGEMENT
# ============================================================

def _generate_api_key(line_user_id: str) -> str:
    """Generate a deterministic but unique API key per user."""
    secret = os.getenv("API_KEY_SECRET", "presale-secret-change-me")
    token = hmac.new(secret.encode(), line_user_id.encode(), hashlib.sha256).hexdigest()
    return f"pk_{token[:32]}"


def get_api_key(line_user_id: str) -> str | None:
    """Get the Platform API key for a user."""
    user = get_user_by_line_id(line_user_id)
    return user["api_key"] if user else None


def validate_api_key(api_key: str) -> dict | None:
    """Validate an API key and return the user. Used by Platform API."""
    users = _load_users()
    for user in users.values():
        if user.get("api_key") == api_key:
            return user
    return None


# ============================================================
# REGISTRATION FLOW STATE MACHINE
# ============================================================
# Manages the multi-step registration conversation in LINE

_reg_states: dict = {}  # { line_user_id: { step, data } }

REG_STEPS = ["ask_name", "ask_team", "confirm"]


def start_registration(line_user_id: str, display_name: str):
    """Begin registration flow for a new user."""
    _reg_states[line_user_id] = {
        "step": "ask_name",
        "data": {"display_name": display_name}
    }


def get_reg_state(line_user_id: str) -> dict | None:
    return _reg_states.get(line_user_id)


def advance_reg(line_user_id: str, input_text: str) -> dict:
    """
    Process registration step input.
    Returns { "next_step": str, "message": str, "done": bool, "user": dict|None }
    """
    state = _reg_states.get(line_user_id, {})
    step  = state.get("step")
    data  = state.get("data", {})

    if step == "ask_name":
        data["full_name"] = input_text.strip()
        _reg_states[line_user_id] = {"step": "ask_team", "data": data}
        return {
            "next_step": "ask_team",
            "message": (
                f"✅ สวัสดีครับ {data['full_name']}!\n\n"
                "📌 คุณอยู่ทีมไหนครับ?\n"
                "พิมพ์ชื่อทีมได้เลย เช่น Sales, Partner, Presale"
            ),
            "done": False, "user": None
        }

    elif step == "ask_team":
        data["team"] = input_text.strip()
        _reg_states[line_user_id] = {"step": "confirm", "data": data}
        return {
            "next_step": "confirm",
            "message": (
                f"📋 ยืนยันข้อมูล:\n\n"
                f"👤 ชื่อ : {data['full_name']}\n"
                f"👥 ทีม  : {data['team']}\n\n"
                "ถูกต้องไหมครับ? ตอบ *ยืนยัน* หรือ *แก้ไข*"
            ),
            "done": False, "user": None
        }

    elif step == "confirm":
        if input_text.lower() in ["ยืนยัน", "confirm", "yes", "ok"]:
            user = register_user(
                line_user_id  = line_user_id,
                display_name  = data["display_name"],
                full_name     = data["full_name"],
                team          = data["team"],
            )
            del _reg_states[line_user_id]
            role_label = "👑 Admin (Presale Manager)" if user["role"] == ROLE_ADMIN else "👤 User"
            return {
                "next_step": "done",
                "message": (
                    f"🎉 ลงทะเบียนสำเร็จ!\n\n"
                    f"👤 {user['full_name']} ({user['team']})\n"
                    f"🔑 Role: {role_label}\n\n"
                    "พิมพ์ /help เพื่อดูคำสั่งทั้งหมดได้เลยครับ 🚀"
                ),
                "done": True, "user": user
            }
        else:
            # Reset to ask_name
            _reg_states[line_user_id] = {"step": "ask_name", "data": {"display_name": data["display_name"]}}
            return {
                "next_step": "ask_name",
                "message": "กรุณาพิมพ์ชื่อ-นามสกุลของคุณ:",
                "done": False, "user": None
            }

    return {"next_step": "idle", "message": "พิมพ์ /register เพื่อลงทะเบียน", "done": False, "user": None}


def cancel_registration(line_user_id: str):
    _reg_states.pop(line_user_id, None)


# ============================================================
# SCOPE HELPER — ใช้ใน API calls
# ============================================================

def get_request_scope(line_user_id: str) -> dict:
    """
    Returns the scope dict to attach to every Platform API request.
    Admin: no filter (sees all)
    User: filter by owner_id
    Team Member: filter by team
    """
    user = get_user_by_line_id(line_user_id)
    if not user:
        return {"valid": False}

    scope = {
        "valid":         True,
        "user_id":       user["id"],
        "line_user_id":  line_user_id,
        "role":          user["role"],
        "team":          user["team"],
        "api_key":       user["api_key"],
    }

    if user["role"] == ROLE_ADMIN:
        scope["filter"] = "all"          # Admin sees everything
    elif user["role"] == ROLE_TEAM_MEMBER:
        scope["filter"] = "team"         # See same-team projects
        scope["filter_value"] = user["team"]
    else:
        scope["filter"] = "owner"        # See own projects only
        scope["filter_value"] = user["id"]

    return scope
