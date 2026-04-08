# Project Name: Personal Presale Assistant — LINE Bot
_Last Updated: 2026-04-09_

## Stack & Tech
- **Runtime**: Python 3.11+
- **Web Framework**: FastAPI + uvicorn
- **LINE SDK**: line-bot-sdk 3.11
- **AI**: Anthropic Claude (claude-3-5-haiku-20241022) via anthropic SDK 0.28
- **HTTP Client**: httpx
- **Database**: File-based JSON (users_db.json, projects_db.json) — temporary

## What We've Done (ทำไปแล้ว)
- [x] สร้าง `main.py` — FastAPI webhook server + LINE message handler + conversation state machine
- [x] สร้าง `ai_agent.py` — PresaleVerifyAgent (Claude extract project data จาก free-form text)
- [x] สร้าง `query_agent.py` — PresaleQueryAgent (Claude ตอบคำถามโปรเจค 3 steps: understand → fetch → synthesize)
- [x] สร้าง `user_auth.py` — Multi-account system, registration flow, RBAC (admin/team_member/user)
- [x] สร้าง `platform_api.py` — REST API backend (CRUD projects + dashboard)
- [x] สร้าง `.env.example` — template config ครบทุก key
- [x] สร้าง `requirements.txt`
- [x] Review code ทั้งหมด + วางแผน Implementation step-by-step (2026-04-09)

## In Progress (กำลังทำ)
- [ ] ทดสอบ end-to-end ใน dev environment (ngrok + LINE sandbox)
- [ ] หา ADMIN_LINE_IDS ของทีม Presale

## Next Steps (ทำต่อ)

### Phase 1 — Dev Setup (ทำได้เลย)
- [ ] สมัคร LINE Developer Account → สร้าง Messaging API Channel
- [ ] Copy Channel Secret + Channel Access Token ใส่ `.env`
- [ ] สมัคร Anthropic API key → ใส่ใน `.env`
- [ ] `pip install -r requirements.txt`
- [ ] สร้าง `data/` folder สำหรับ JSON DB
- [ ] รัน Platform API: `uvicorn platform_api:app --port 8000 --reload`
- [ ] รัน LINE Bot: `uvicorn main:app --port 8080 --reload`
- [ ] ติดตั้ง ngrok → expose port 8080 → copy HTTPS URL
- [ ] ตั้ง Webhook URL ใน LINE Console → กด Verify

### Phase 2 — First Test
- [ ] เพิ่ม Bot เป็นเพื่อนใน LINE → ดู user_id จาก log → ใส่ใน `ADMIN_LINE_IDS`
- [ ] ทดสอบ Registration flow (ชื่อ → ทีม → ยืนยัน)
- [ ] ทดสอบส่งข้อมูลโปรเจค (AI extract)
- [ ] ทดสอบ query (สรุปโปรเจค, deadline ใกล้มา)
- [ ] ทดสอบ `/admin users` และ role management

### Phase 3 — Production Hardening
- [ ] เปลี่ยน JSON DB → PostgreSQL หรือ SQLite
- [ ] ตั้ง `API_KEY_SECRET` ที่แข็งแกร่ง
- [ ] Deploy บน server จริงพร้อม HTTPS
- [ ] เปลี่ยน `ENVIRONMENT=production`, ปิด `reload=True`

## Key Decisions (ตัดสินใจอะไรไปแล้ว)

- **2 server แยกกัน**: Platform API รัน port 8000, LINE Bot รัน port 8080 — ทำให้ scale แยกกันได้
- **File-based JSON DB ก่อน**: ยังไม่ใช้ database จริง เพื่อ dev ง่าย โดย `DATA_FILE` และ `USERS_FILE` config ผ่าน env
- **Claude model = haiku**: ใช้ claude-3-5-haiku-20241022 เพราะ cost-effective สำหรับ extraction งาน
- **Per-user API key**: แต่ละ user มี API key ของตัวเอง (generate จาก HMAC-SHA256) → Platform API filter ข้อมูลตาม key → data isolation โดยอัตโนมัติ
- **RBAC 3 ระดับ**: admin (เห็นทุกอย่าง) / team_member (เห็น team เดียวกัน) / user (เห็นของตัวเอง)
- **ADMIN_LINE_IDS**: ใส่ LINE userID ของ admin ใน `.env` เพื่อ auto-promote ตอน register
- **Required fields**: name, customer, desc เท่านั้นที่บังคับก่อน save — ที่เหลือเป็น optional

## Important Notes
- ห้าม commit `.env` จริงเข้า git — ใช้ `.env.example` แทน
- `users_db.json` เก็บ API key ของ user — ถ้า reset file user ต้อง register ใหม่
- LINE Webhook ต้องเป็น HTTPS เท่านั้น — ngrok ใช้ได้สำหรับ dev
- Conversation state เก็บใน memory (`conversation_states` dict) — restart server = state หาย, user ต้องส่งข้อมูลใหม่
