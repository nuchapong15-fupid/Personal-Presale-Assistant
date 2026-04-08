"""
=============================================================
 Presale Platform — Multi-Account REST API Server
=============================================================
 รองรับ Multi-Account ด้วย Role-Based Access Control:
   admin       → เห็นและจัดการโปรเจคทุกคน
   team_member → เห็นโปรเจคใน team เดียวกัน
   user        → เห็นเฉพาะโปรเจคของตัวเอง

 Auth: Bearer token = per-user API key (จาก user_auth.py)
       Master key    = PLATFORM_API_KEY (สำหรับ admin)
=============================================================
"""

import os
import json
import uuid
from datetime import datetime
from pathlib import Path
from fastapi import FastAPI, HTTPException, Depends, Header, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional
from user_auth import validate_api_key, get_all_users, update_user_role

app = FastAPI(title="Presale Platform API — Multi-Account", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
)

DATA_FILE       = Path(os.getenv("PROJECTS_DB_PATH", "data/projects_db.json"))
USERS_FILE      = Path(os.getenv("USERS_DB_PATH",   "data/users_db.json"))
MASTER_API_KEY  = os.getenv("PLATFORM_API_KEY", "dev-key-12345")


# ── DB helpers ────────────────────────────────────────────────
def load_db() -> list:
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    return json.loads(DATA_FILE.read_text(encoding="utf-8")) if DATA_FILE.exists() else []

def save_db(data: list):
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    DATA_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


# ============================================================
# AUTH — Multi-Account aware
# ============================================================

class AuthContext:
    """Resolved caller identity and access scope."""
    def __init__(self, user: dict | None, is_master: bool):
        self.user      = user
        self.is_master = is_master          # master key = full access
        self.role      = user["role"] if user else ("admin" if is_master else None)
        self.user_id   = user["id"]   if user else None
        self.team      = user["team"] if user else None

    @property
    def is_admin(self) -> bool:
        return self.is_master or self.role == "admin"

    def can_access_project(self, project: dict) -> bool:
        """Check if caller is allowed to read this project."""
        if self.is_admin:
            return True
        if self.role == "team_member" and project.get("team") == self.team:
            return True
        if self.role == "user" and project.get("owner_id") == self.user_id:
            return True
        return False

    def can_write_project(self, project: dict) -> bool:
        """Check if caller can modify this project."""
        if self.is_admin:
            return True
        return project.get("owner_id") == self.user_id


def get_auth(authorization: str = Header(None)) -> AuthContext:
    """Dependency: resolve caller from Bearer token."""
    if not authorization:
        raise HTTPException(status_code=401, detail="Missing Authorization header")
    token = authorization.replace("Bearer ", "").strip()

    # Check master key first
    if token == MASTER_API_KEY:
        return AuthContext(user=None, is_master=True)

    # Check per-user API key
    user = validate_api_key(token)
    if user:
        return AuthContext(user=user, is_master=False)

    raise HTTPException(status_code=403, detail="Invalid API key")


# ============================================================
# MODELS
# ============================================================
class ProjectCreate(BaseModel):
    name:             str
    customer:         str
    sales:            Optional[str] = None
    partner:          Optional[str] = None
    source:           Optional[str] = "IM / Chat"
    sourceRef:        Optional[str] = None
    receivedDate:     Optional[str] = None
    loggedBy:         Optional[str] = None
    desc:             Optional[str] = None
    value:            Optional[float] = 0
    currency:         Optional[str] = "THB"
    prob:             Optional[int] = 30
    phase:            Optional[str] = "Lead / Inquiry"
    status:           Optional[str] = "Active"
    proposalDeadline: Optional[str] = None
    decisionDate:     Optional[str] = None
    goLive:           Optional[str] = None
    team:             Optional[str] = None   # ← NEW


class StatusUpdate(BaseModel):
    phase:  Optional[str] = None
    status: Optional[str] = None
    prob:   Optional[int] = None
    note:   Optional[str] = None
    by:     Optional[str] = None


class RoleUpdate(BaseModel):
    line_user_id: str
    new_role:     str   # admin | user | team_member


# ============================================================
# ENDPOINTS — PROJECTS
# ============================================================

@app.get("/api/projects")
def list_projects(
    phase:   str = Query(None),
    status:  str = Query(None),
    team:    str = Query(None),
    auth:    AuthContext = Depends(get_auth)
):
    """
    List projects — filtered by caller's access scope automatically.
    Admin: all projects. User: own projects only. Team: same-team projects.
    """
    projects = load_db()

    # ── Scope filter (enforced server-side) ──────────────────
    if not auth.is_admin:
        projects = [p for p in projects if auth.can_access_project(p)]

    # ── Optional query filters ───────────────────────────────
    if phase:  projects = [p for p in projects if p.get("phase")  == phase]
    if status: projects = [p for p in projects if p.get("status") == status]
    if team and auth.is_admin:  # only admin can filter by team
        projects = [p for p in projects if p.get("team") == team]

    return {
        "count":    len(projects),
        "scope":    "all" if auth.is_admin else auth.role,
        "projects": projects
    }


@app.post("/api/projects", status_code=201)
def create_project(body: ProjectCreate, auth: AuthContext = Depends(get_auth)):
    """Create a project. Owner is set to calling user automatically."""
    projects = load_db()
    now = datetime.utcnow().isoformat()

    project = {
        "id":          str(uuid.uuid4())[:8],
        "createdAt":   now,
        # ── Ownership fields (auto-set) ───────────────────────
        "owner_id":    auth.user_id,
        "owner_name":  auth.user["full_name"] if auth.user else "admin",
        "team":        body.team or (auth.team if auth.user else "admin"),
        # ── Project data ──────────────────────────────────────
        **body.dict(exclude={"team"}),
        "history": [{
            "date":   now,
            "type":   "created",
            "action": "Project logged via LINE Bot",
            "note":   f"Source: {body.sourceRef or body.source}",
            "by":     body.loggedBy or (auth.user["full_name"] if auth.user else "admin")
        }]
    }

    projects.insert(0, project)
    save_db(projects)
    return {"id": project["id"], "message": "Project created", "project": project}


@app.get("/api/projects/{project_id}")
def get_project(project_id: str, auth: AuthContext = Depends(get_auth)):
    projects = load_db()
    project  = next((p for p in projects if p["id"] == project_id), None)
    if not project:
        raise HTTPException(status_code=404, detail="Not found")
    if not auth.can_access_project(project):
        raise HTTPException(status_code=403, detail="Access denied")
    return project


@app.patch("/api/projects/{project_id}/status")
def update_status(project_id: str, body: StatusUpdate, auth: AuthContext = Depends(get_auth)):
    projects = load_db()
    project  = next((p for p in projects if p["id"] == project_id), None)
    if not project:
        raise HTTPException(status_code=404, detail="Not found")
    if not auth.can_write_project(project):
        raise HTTPException(status_code=403, detail="Access denied — not your project")

    now, changes = datetime.utcnow().isoformat(), []
    if body.phase  and body.phase  != project.get("phase"):
        changes.append(f"Phase: {project['phase']} → {body.phase}");  project["phase"]  = body.phase
    if body.status and body.status != project.get("status"):
        changes.append(f"Status: {project['status']} → {body.status}"); project["status"] = body.status
    if body.prob is not None and body.prob != project.get("prob"):
        changes.append(f"Win Prob: {project['prob']}% → {body.prob}%"); project["prob"]   = body.prob

    if changes:
        project.setdefault("history", []).append({
            "date": now, "type": "update",
            "action": " | ".join(changes),
            "note": body.note or "", "by": body.by or "API"
        })
    save_db(projects)
    return {"message": "Updated", "changes": changes, "project": project}


@app.delete("/api/projects/{project_id}")
def delete_project(project_id: str, auth: AuthContext = Depends(get_auth)):
    projects = load_db()
    project  = next((p for p in projects if p["id"] == project_id), None)
    if not project:
        raise HTTPException(status_code=404, detail="Not found")
    if not auth.can_write_project(project):
        raise HTTPException(status_code=403, detail="Access denied")
    save_db([p for p in projects if p["id"] != project_id])
    return {"message": "Deleted"}


# ============================================================
# ENDPOINTS — DASHBOARD (scope-aware)
# ============================================================

@app.get("/api/dashboard")
def dashboard(auth: AuthContext = Depends(get_auth)):
    """Pipeline summary — filtered to caller's access scope."""
    all_projects = load_db()

    # Apply same scope filter as list_projects
    if auth.is_admin:
        projects = all_projects
    else:
        projects = [p for p in all_projects if auth.can_access_project(p)]

    active   = [p for p in projects if p.get("status") == "Active"]
    pipeline = sum((p.get("value") or 0) * (35 if p.get("currency") == "USD" else 1) for p in active)
    weighted = sum(
        (p.get("value") or 0) * (35 if p.get("currency") == "USD" else 1) * (p.get("prob", 30) / 100)
        for p in active
    )
    phase_counts = {}
    for p in projects:
        phase_counts[p.get("phase", "Unknown")] = phase_counts.get(p.get("phase", "Unknown"), 0) + 1

    return {
        "scope":           "all" if auth.is_admin else auth.role,
        "total_projects":  len(projects),
        "active_projects": len(active),
        "won_projects":    len([p for p in projects if p.get("status") == "Won"]),
        "pipeline_thb":    round(pipeline, 2),
        "weighted_thb":    round(weighted, 2),
        "by_phase":        phase_counts,
    }


# ============================================================
# ENDPOINTS — USER MANAGEMENT (Admin only)
# ============================================================

@app.get("/api/users")
def list_users(auth: AuthContext = Depends(get_auth)):
    """Admin only: list all registered users."""
    if not auth.is_admin:
        raise HTTPException(status_code=403, detail="Admin only")
    return {"users": get_all_users()}


@app.patch("/api/users/role")
def change_role(body: RoleUpdate, auth: AuthContext = Depends(get_auth)):
    """Admin only: change a user's role."""
    if not auth.is_admin:
        raise HTTPException(status_code=403, detail="Admin only")
    ok = update_user_role(body.line_user_id, body.new_role, by_admin_id="master")
    if not ok:
        raise HTTPException(status_code=404, detail="User not found")
    return {"message": f"Role updated to {body.new_role}"}


# ============================================================
# HEALTH
# ============================================================

@app.get("/health")
def health():
    return {"status": "ok", "service": "Presale Platform API v2 (Multi-Account)"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("platform_api:app", host="0.0.0.0", port=8000, reload=True)
