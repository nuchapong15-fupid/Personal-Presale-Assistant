"""
=============================================================
 Presale AI Verification Agent
=============================================================
 Uses Claude API to:
   1. Detect if a message looks like a project requirement
   2. Extract structured project data from natural language
   3. Validate completeness and flag missing required fields
   4. Fill missing fields from follow-up answers
=============================================================
"""

import os
import json
import re
from datetime import datetime
import anthropic

CLAUDE_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")

# Required fields that MUST be present before saving
REQUIRED_FIELDS = ["name", "customer", "desc"]

# Important but not blocking (just warn)
RECOMMENDED_FIELDS = ["value", "deadline", "sales", "phase"]

# Valid presale phases
VALID_PHASES = [
    "Lead / Inquiry",
    "Qualification",
    "Proposal / Solution Design",
    "Presentation / POC",
    "TOR Submitted",
    "Closing"
]


class PresaleVerifyAgent:
    """
    AI Agent that wraps Claude to handle presale data extraction
    and verification from natural language LINE messages.
    """

    def __init__(self):
        self.client = anthropic.Anthropic(api_key=CLAUDE_API_KEY)
        self.model  = "claude-3-5-haiku-20241022"  # Fast & cost-effective

    # ──────────────────────────────────────────────────────────
    # 1. DETECT: Does this message look like a project?
    # ──────────────────────────────────────────────────────────
    def looks_like_project(self, text: str) -> bool:
        """
        Quick heuristic check before calling full AI extraction.
        Saves API cost for casual messages.
        """
        keywords = [
            "project", "โปรเจค", "requirement", "ลูกค้า", "customer",
            "rfq", "rfp", "proposal", "bid", "เสนอราคา", "tender",
            "solution", "network", "server", "cloud", "security",
            "upgrade", "implement", "install", "deploy", "migration",
            "budget", "งบ", "mbht", "thb", "usd", "million", "ล้าน"
        ]
        lower = text.lower()
        return any(kw in lower for kw in keywords) and len(text) > 30

    # ──────────────────────────────────────────────────────────
    # 2. EXTRACT: Parse natural language → structured data
    # ──────────────────────────────────────────────────────────
    def extract_project_data(self, text: str) -> tuple[dict, list]:
        """
        Call Claude to extract project fields from free-form text.
        Returns: (extracted_data_dict, list_of_missing_required_fields)
        """
        today = datetime.today().strftime("%Y-%m-%d")

        prompt = f"""
You are a Presale Manager AI assistant. Extract structured project data from the following message.

Today's date: {today}

Message:
\"\"\"
{text}
\"\"\"

Extract and return ONLY a valid JSON object with these fields:
{{
  "name":          "Project name (string, required)",
  "customer":      "Customer / end-user company name (string, required)",
  "sales":         "Sales person name (string or null)",
  "partner":       "Technology partner or vendor (string or null)",
  "source_ref":    "Reference such as email subject or chat context (string or null)",
  "desc":          "Project requirement description in 1-3 sentences (string, required)",
  "value":         "Estimated deal value as number only, no commas (number or null)",
  "currency":      "THB, USD, or SGD (string, default THB)",
  "prob":          "Win probability 0-100 based on context clues (number, default 30)",
  "phase":         "One of: Lead / Inquiry, Qualification, Proposal / Solution Design, Presentation / POC, TOR Submitted, Closing (string, default: Lead / Inquiry)",
  "deadline":      "Proposal deadline as YYYY-MM-DD (string or null)",
  "decision_date": "Customer decision date as YYYY-MM-DD (string or null)",
  "go_live":       "Expected go-live date as YYYY-MM-DD (string or null)"
}}

Rules:
- Convert relative dates like "end of this month", "30 เม.ย.", "next Friday" to YYYY-MM-DD
- If value has M (million) multiply by 1000000, K by 1000
- Set prob higher (50-70) if message mentions "interested", "selected", "shortlisted"
- Set prob lower (10-25) if message mentions "exploring", "comparing", "not sure"
- For Thai text: ลูกค้า=customer, มูลค่า=value, กำหนดส่ง=deadline
- Return ONLY the JSON, no explanation, no markdown fences
"""

        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=800,
                messages=[{"role": "user", "content": prompt}]
            )
            raw = response.content[0].text.strip()

            # Clean up any accidental markdown
            raw = re.sub(r"^```json\s*", "", raw)
            raw = re.sub(r"\s*```$", "", raw)

            data = json.loads(raw)

            # Validate and clean
            data = self._clean_extracted_data(data)

            # Find missing required fields
            missing = [f for f in REQUIRED_FIELDS if not data.get(f)]

            return data, missing

        except (json.JSONDecodeError, anthropic.APIError) as e:
            # Fallback: return empty data with all required fields missing
            print(f"[AI Agent] Extraction error: {e}")
            return {}, REQUIRED_FIELDS

    # ──────────────────────────────────────────────────────────
    # 3. VERIFY: Validate data quality
    # ──────────────────────────────────────────────────────────
    def verify_project_data(self, data: dict) -> tuple[bool, list[str]]:
        """
        Validate extracted data quality.
        Returns: (is_valid, list_of_issues)
        """
        issues = []

        # Required field check
        for field in REQUIRED_FIELDS:
            if not data.get(field):
                issues.append(f"Missing required field: {field}")

        # Value sanity check
        if data.get("value") and float(data["value"]) > 1_000_000_000:
            issues.append("Deal value seems unusually high (>1B) — please confirm")

        # Phase validation
        if data.get("phase") and data["phase"] not in VALID_PHASES + ["Won", "Lost"]:
            data["phase"] = "Lead / Inquiry"

        # Probability range
        prob = data.get("prob", 30)
        if not (0 <= int(prob) <= 100):
            data["prob"] = 30

        is_valid = len([i for i in issues if "Missing required" in i]) == 0
        return is_valid, issues

    # ──────────────────────────────────────────────────────────
    # 4. FILL: Merge follow-up answers into existing data
    # ──────────────────────────────────────────────────────────
    def fill_missing_fields(
        self, existing_data: dict, missing_fields: list, new_text: str
    ) -> tuple[dict, list]:
        """
        Given existing partial data, missing fields, and a follow-up text,
        ask Claude to extract just the missing fields from the new text.
        """
        today = datetime.today().strftime("%Y-%m-%d")

        fields_desc = {
            "name":     "Project name",
            "customer": "Customer company name",
            "value":    "Deal value (number in THB)",
            "deadline": "Proposal deadline (YYYY-MM-DD)",
            "sales":    "Sales person name",
            "phase":    "Project phase",
            "desc":     "Requirement description"
        }

        needed = {k: fields_desc.get(k, k) for k in missing_fields}

        prompt = f"""
Today: {today}
Existing project data: {json.dumps(existing_data, ensure_ascii=False)}
Still missing: {json.dumps(needed, ensure_ascii=False)}

User's follow-up message: "{new_text}"

Extract ONLY the missing fields from the message.
Return a JSON object with only the found fields (skip any you cannot determine).
Convert dates to YYYY-MM-DD. Convert values with M/K suffix to numbers.
Return ONLY valid JSON, no explanation.
"""

        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=300,
                messages=[{"role": "user", "content": prompt}]
            )
            raw = response.content[0].text.strip()
            raw = re.sub(r"^```json\s*", "", raw)
            raw = re.sub(r"\s*```$", "", raw)

            new_fields = json.loads(raw)

            # Merge into existing data
            updated = {**existing_data, **{k: v for k, v in new_fields.items() if v}}
            updated = self._clean_extracted_data(updated)

            still_missing = [f for f in REQUIRED_FIELDS if not updated.get(f)]
            return updated, still_missing

        except Exception as e:
            print(f"[AI Agent] Fill missing error: {e}")
            return existing_data, missing_fields

    # ──────────────────────────────────────────────────────────
    # PRIVATE: Clean and normalize extracted data
    # ──────────────────────────────────────────────────────────
    def _clean_extracted_data(self, data: dict) -> dict:
        # Ensure value is numeric
        if data.get("value"):
            try:
                data["value"] = float(str(data["value"]).replace(",", ""))
            except ValueError:
                data["value"] = None

        # Ensure prob is int 0-100
        try:
            data["prob"] = max(0, min(100, int(data.get("prob", 30))))
        except (ValueError, TypeError):
            data["prob"] = 30

        # Default currency
        if not data.get("currency"):
            data["currency"] = "THB"

        # Default phase
        if not data.get("phase") or data["phase"] not in VALID_PHASES:
            data["phase"] = "Lead / Inquiry"

        return data


# ============================================================
# QUICK TEST (run: python ai_agent.py)
# ============================================================
if __name__ == "__main__":
    agent = PresaleVerifyAgent()

    test_messages = [
        # Thai natural language
        "เพิ่งคุยกับ Krit มาครับ ลูกค้า Bangkok Hospital ต้องการทำ SOC + SIEM "
        "งบประมาณประมาณ 3 ล้านบาท deadline ส่ง proposal ปลายเดือนนี้ "
        "เขาอยู่ระหว่าง evaluate 3 เจ้าครับ",

        # Mixed Thai-English
        "New project from SCG - Network Upgrade ทั้ง campus 5M THB "
        "partner: Cisco, sales: สมชาย deadline 30 April",

        # Forwarded email style
        "Fwd: RFQ - Server Virtualization\nลูกค้า: PTT Digital\n"
        "Requirement: migrate 10 servers to VMware\nBudget: USD 80,000\n"
        "Decision by end of Q2"
    ]

    for msg in test_messages:
        print("\n" + "="*60)
        print(f"INPUT: {msg[:80]}...")
        data, missing = agent.extract_project_data(msg)
        is_valid, issues = agent.verify_project_data(data)
        print(f"EXTRACTED: {json.dumps(data, ensure_ascii=False, indent=2)}")
        print(f"MISSING: {missing}")
        print(f"VALID: {is_valid}, ISSUES: {issues}")
