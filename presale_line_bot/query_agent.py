"""
=============================================================
 Presale Query Agent — Ask anything about your projects
=============================================================
 User ถามผ่าน LINE → Agent ดึงข้อมูลจาก Platform API
 → Claude สรุปเป็นภาษาธรรมดาตอบกลับ LINE

 รองรับคำถามเช่น:
   - "สรุปโปรเจค SCG"
   - "โปรเจคไหน deadline ใกล้มา"
   - "pipeline ทั้งหมดเท่าไหร่"
   - "โปรเจค phase proposal มีอะไรบ้าง"
   - "สรุปสัปดาห์นี้"
   - "win probability สูงสุด 3 อันดับ"
=============================================================
"""

import os
import json
import httpx
import anthropic
from datetime import datetime, timedelta

CLAUDE_API_KEY       = os.getenv("ANTHROPIC_API_KEY", "")
PRESALE_PLATFORM_URL = os.getenv("PRESALE_PLATFORM_URL", "http://localhost:8000/api")
PLATFORM_API_KEY     = os.getenv("PLATFORM_API_KEY", "dev-key-12345")

# คีย์เวิร์ดที่บ่งบอกว่าเป็นคำถาม ไม่ใช่การบันทึกโปรเจคใหม่
QUERY_KEYWORDS = [
    "สรุป", "summary", "บอก", "ดู", "แสดง", "มี", "มีอะไร",
    "เท่าไหร่", "กี่", "ไหน", "อะไร", "ทั้งหมด", "ภาพรวม",
    "deadline", "ใกล้", "urgent", "dashboard", "pipeline",
    "phase", "status", "ค้นหา", "หา", "find", "search",
    "win", "probability", "prob", "top", "อันดับ", "รายงาน",
    "report", "สัปดาห์", "เดือน", "วันนี้", "week", "month"
]


class PresaleQueryAgent:
    """
    AI Agent สำหรับตอบคำถามเกี่ยวกับโปรเจคจาก LINE
    ทำงาน 3 ขั้นตอน:
    1. Understand  — วิเคราะห์คำถามว่าต้องการข้อมูลแบบไหน
    2. Fetch       — ดึงข้อมูลจาก Platform API
    3. Synthesize  — ใช้ Claude สรุปเป็นคำตอบ
    """

    def __init__(self):
        self.client  = anthropic.Anthropic(api_key=CLAUDE_API_KEY)
        self.model   = "claude-3-5-haiku-20241022"
        self.headers = {
            "Authorization": f"Bearer {PLATFORM_API_KEY}",
            "Content-Type":  "application/json"
        }

    # ─────────────────────────────────────────────────────────
    # PUBLIC: ตรวจว่าเป็นคำถามหรือไม่
    # ─────────────────────────────────────────────────────────
    def is_query(self, text: str) -> bool:
        lower = text.lower()
        return any(kw in lower for kw in QUERY_KEYWORDS) and len(text) > 5

    # ─────────────────────────────────────────────────────────
    # PUBLIC: รับคำถาม → คืนคำตอบเป็น string สำหรับ LINE
    # ─────────────────────────────────────────────────────────
    def answer(self, question: str, api_key: str = None) -> str:
        """
        Answer a question about projects.
        api_key: per-user key so Platform API returns only their data.
                 Falls back to PLATFORM_API_KEY if not provided.
        """
        if api_key:
            self.headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type":  "application/json"
            }
        try:
            query_plan   = self._understand_query(question)
            context_data = self._fetch_data(query_plan)
            return self._synthesize_answer(question, context_data, query_plan)
        except httpx.ConnectError:
            return "⚠️ ไม่สามารถเชื่อมต่อ Platform API ได้ กรุณาตรวจสอบ server ครับ"
        except Exception as e:
            return f"❌ เกิดข้อผิดพลาด: {str(e)}"

    # ─────────────────────────────────────────────────────────
    # STEP 1: ให้ Claude วิเคราะห์คำถามว่าต้องการข้อมูลอะไร
    # ─────────────────────────────────────────────────────────
    def _understand_query(self, question: str) -> dict:
        today = datetime.today().strftime("%Y-%m-%d")
        prompt = f"""
You are a presale data assistant. Analyze this question and return a JSON query plan.

Today: {today}
Question: "{question}"

Return JSON with:
{{
  "query_type": one of ["specific_project", "phase_filter", "deadline_alert", "pipeline_summary", "top_list", "search", "dashboard"],
  "filters": {{
    "phase": null or phase name,
    "status": null or "Active"|"On Hold"|"Won"|"Lost",
    "search_term": null or keyword to search project name/customer,
    "deadline_within_days": null or number of days,
    "sort_by": null or "prob"|"value"|"deadline",
    "limit": null or number (for top lists)
  }},
  "answer_style": "brief"|"detailed"|"list"|"number_only"
}}

Examples:
- "สรุปโปรเจค SCG" → specific_project, search_term: "SCG", detailed
- "deadline ใกล้มาโปรเจคไหนบ้าง" → deadline_alert, deadline_within_days: 14, list
- "pipeline ทั้งหมด" → dashboard, brief
- "โปรเจค phase proposal มีอะไร" → phase_filter, phase: "Proposal / Solution Design", list
- "win probability สูง 3 อันดับ" → top_list, sort_by: "prob", limit: 3, list
- "โปรเจค active ทั้งหมด" → phase_filter, status: "Active", list
Return ONLY valid JSON.
"""
        try:
            res = self.client.messages.create(
                model=self.model, max_tokens=300,
                messages=[{"role": "user", "content": prompt}]
            )
            import re
            raw = res.content[0].text.strip()
            raw = re.sub(r"^```json\s*", "", raw)
            raw = re.sub(r"\s*```$", "", raw)
            return json.loads(raw)
        except Exception:
            # Fallback to dashboard summary
            return {"query_type": "dashboard", "filters": {}, "answer_style": "brief"}

    # ─────────────────────────────────────────────────────────
    # STEP 2: ดึงข้อมูลจาก Platform API ตาม query plan
    # ─────────────────────────────────────────────────────────
    def _fetch_data(self, plan: dict) -> dict:
        qtype   = plan.get("query_type", "dashboard")
        filters = plan.get("filters", {})
        data    = {}

        with httpx.Client(headers=self.headers, timeout=10.0) as client:

            # Always get dashboard for context
            dash_res = client.get(f"{PRESALE_PLATFORM_URL}/dashboard")
            data["dashboard"] = dash_res.json() if dash_res.status_code == 200 else {}

            if qtype in ["specific_project", "search", "phase_filter",
                         "deadline_alert", "top_list", "pipeline_summary"]:

                # Build query params
                params = {}
                if filters.get("phase"):
                    params["phase"] = filters["phase"]
                if filters.get("status"):
                    params["status"] = filters["status"]

                proj_res = client.get(f"{PRESALE_PLATFORM_URL}/projects", params=params)
                all_projects = proj_res.json().get("projects", []) if proj_res.status_code == 200 else []

                # Apply additional filters in memory
                if filters.get("search_term"):
                    term = filters["search_term"].lower()
                    all_projects = [
                        p for p in all_projects
                        if term in p.get("name", "").lower()
                        or term in p.get("customer", "").lower()
                        or term in p.get("partner", "").lower()
                        or term in p.get("sales", "").lower()
                    ]

                if filters.get("deadline_within_days"):
                    days = int(filters["deadline_within_days"])
                    today = datetime.today().date()
                    cutoff = today + timedelta(days=days)
                    filtered = []
                    for p in all_projects:
                        dl = p.get("proposalDeadline") or p.get("decisionDate")
                        if dl:
                            try:
                                dl_date = datetime.strptime(dl, "%Y-%m-%d").date()
                                if today <= dl_date <= cutoff:
                                    p["_days_left"] = (dl_date - today).days
                                    filtered.append(p)
                            except ValueError:
                                pass
                    all_projects = sorted(filtered, key=lambda x: x.get("_days_left", 999))

                if filters.get("sort_by") == "prob":
                    all_projects = sorted(all_projects, key=lambda x: -(x.get("prob") or 0))
                elif filters.get("sort_by") == "value":
                    all_projects = sorted(all_projects, key=lambda x: -(x.get("value") or 0))
                elif filters.get("sort_by") == "deadline":
                    def dl_key(p):
                        dl = p.get("proposalDeadline") or p.get("decisionDate") or "9999-12-31"
                        return dl
                    all_projects = sorted(all_projects, key=dl_key)

                if filters.get("limit"):
                    all_projects = all_projects[:int(filters["limit"])]

                data["projects"] = all_projects

        return data

    # ─────────────────────────────────────────────────────────
    # STEP 3: Claude สังเคราะห์คำตอบเป็นภาษาธรรมดา
    # ─────────────────────────────────────────────────────────
    def _synthesize_answer(self, question: str, data: dict, plan: dict) -> str:
        today = datetime.today().strftime("%d %b %Y")
        style = plan.get("answer_style", "brief")

        # Trim project data for token efficiency
        projects = data.get("projects", [])
        slim_projects = []
        for p in projects[:20]:  # max 20 projects
            slim_projects.append({
                "id":       p.get("id"),
                "name":     p.get("name"),
                "customer": p.get("customer"),
                "sales":    p.get("sales"),
                "phase":    p.get("phase"),
                "status":   p.get("status"),
                "value":    p.get("value"),
                "currency": p.get("currency", "THB"),
                "prob":     p.get("prob"),
                "proposalDeadline": p.get("proposalDeadline"),
                "decisionDate":     p.get("decisionDate"),
                "desc":     (p.get("desc") or "")[:120],
                "_days_left": p.get("_days_left"),
                "history_count": len(p.get("history", []))
            })

        prompt = f"""
You are a Presale Manager AI assistant. Answer the user's question in Thai (mixed with English technical terms is fine).
Today: {today}

User question: "{question}"

Dashboard data: {json.dumps(data.get("dashboard", {}), ensure_ascii=False)}
Matching projects ({len(slim_projects)} results): {json.dumps(slim_projects, ensure_ascii=False)}

Answer style: {style}
- "brief": 3-5 lines max, just key facts
- "list": use bullet points, show project name + key metric
- "detailed": full summary for one project (phase, value, deadline, description, last update)
- "number_only": just answer the number/count

Rules:
- Write in Thai, keep it conversational for LINE chat
- Use emoji sparingly (1-2 per message max)
- Format numbers nicely: 3,000,000 → 3M THB
- For dates use: "30 เม.ย.", "15 พ.ค."
- For deadlines highlight urgency: "⚠️ 3 วัน" if ≤7 days
- If no projects found, say so clearly and suggest what to check
- Keep max 20 lines total (LINE wraps long messages)
- End with a helpful follow-up tip if relevant
"""

        res = self.client.messages.create(
            model=self.model,
            max_tokens=600,
            messages=[{"role": "user", "content": prompt}]
        )
        return res.content[0].text.strip()


# ============================================================
# EXAMPLE QUERIES for testing
# ============================================================
EXAMPLE_QUERIES = [
    "สรุปโปรเจค SCG",
    "deadline ใกล้มาโปรเจคไหนบ้าง",
    "pipeline ทั้งหมดเท่าไหร่",
    "โปรเจค phase proposal มีอะไรบ้าง",
    "win probability สูงสุด 3 อันดับ",
    "โปรเจค on hold มีกี่อัน",
    "ภาพรวม presale สัปดาห์นี้",
    "โปรเจคที่ sales สมชายดูแลมีอะไรบ้าง",
]

if __name__ == "__main__":
    agent = PresaleQueryAgent()
    for q in EXAMPLE_QUERIES[:3]:
        print(f"\n❓ {q}")
        print(agent.answer(q))
        print("-" * 50)
