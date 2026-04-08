from __future__ import annotations

import secrets
import time
from pathlib import Path
from typing import Any, Optional

import asyncio
import re

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, model_validator

from .config import load_config
from .imapsync_runner import ImapEndpoint, JobParams, build_imapsync_args, run_imapsync
from .storage import Storage


cfg = load_config()
db_path = cfg.data_dir / "db.sqlite3"
logs_dir = cfg.data_dir / "LOG_imapsync"
tmp_dir = cfg.data_dir / "tmp"
logs_dir.mkdir(parents=True, exist_ok=True)
tmp_dir.mkdir(parents=True, exist_ok=True)
store = Storage(db_path)

app = FastAPI(title="imapsyc-ui backend", version="0.1.0")
sem = asyncio.Semaphore(max(1, cfg.max_workers))

SESSION_COOKIE = "imapsyc_session"


def _ensure_admin_exists() -> None:
    # Create the initial admin user once (no public signup).
    if not cfg.admin_password:
        return
    store.ensure_user(cfg.admin_user, cfg.admin_password, role="admin", active=True)


_ensure_admin_exists()


def _get_current_user(request: Request) -> tuple[str, str]:
    sid = request.cookies.get(SESSION_COOKIE) or ""
    if not sid:
        raise HTTPException(status_code=401, detail="Not signed in")
    username = store.get_session_user(sid, ttl_seconds=cfg.session_ttl_seconds)
    if not username:
        raise HTTPException(status_code=401, detail="Session expired")
    u = store.get_user(username)
    if not u or not int(u.get("active") or 0):
        raise HTTPException(status_code=401, detail="User disabled")
    return username, str(u.get("role") or "viewer")


def require_admin(request: Request) -> str:
    username, role = _get_current_user(request)
    if role != "admin" or username != cfg.admin_user:
        # Hard lock: only the configured admin user can manage users.
        raise HTTPException(status_code=403, detail="Admin only")
    return username


def require_operator(request: Request) -> tuple[str, str]:
    username, role = _get_current_user(request)
    if role not in ("operator", "admin"):
        raise HTTPException(status_code=403, detail="Operator only")
    return username, role


class EndpointIn(BaseModel):
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(ge=1, le=65535, default=993)
    user: str = Field(min_length=1, max_length=255)
    password: str = Field(default="", max_length=512)
    ssl_mode: str = Field(default="ssl", pattern="^(ssl|tls|none)$")
    authmech: str = Field(default="LOGIN", max_length=32)
    oauth_access_token: Optional[str] = Field(default=None, max_length=8192)
    oauth_direct: Optional[str] = Field(default=None, max_length=16384)
    authuser: Optional[str] = Field(default=None, max_length=255)
    proxyauth: bool = False

    @model_validator(mode="after")
    def _validate_auth(self) -> "EndpointIn":
        auth = (self.authmech or "LOGIN").upper()
        host_lc = (self.host or "").strip().lower()
        if host_lc in ("outlook.office365.com",) or host_lc.endswith(".office365.com"):
            if auth != "XOAUTH2":
                raise ValueError("Office365/Outlook IMAP requires XOAUTH2 (Basic Auth is blocked)")
        if auth == "XOAUTH2":
            if not ((self.oauth_access_token or "").strip() or (self.oauth_direct or "").strip()):
                raise ValueError("XOAUTH2 requires oauth_access_token or oauth_direct")
        else:
            if not (self.password or "").strip():
                raise ValueError("Password is required (or use XOAUTH2 + token)")
        if self.proxyauth and not (self.authuser or "").strip():
            raise ValueError("proxyauth requires authuser")
        return self


class JobCreateIn(BaseModel):
    src: EndpointIn
    dst: EndpointIn
    dry_run: bool = False
    extra_flags: list[str] = []
    extra_args: str = Field(default="", max_length=16384)
    folder: Optional[str] = Field(default=None, max_length=255)
    skipfolder: Optional[str] = Field(default=None, max_length=255)
    maxage: Optional[int] = Field(default=None, ge=0, le=365000)
    minage: Optional[int] = Field(default=None, ge=0, le=365000)
    maxsize: Optional[int] = Field(default=None, ge=0, le=2_147_483_647)
    minsize: Optional[int] = Field(default=None, ge=0, le=2_147_483_647)

    @model_validator(mode="after")
    def _validate_presets(self) -> "JobCreateIn":
        flags = set(self.extra_flags or [])
        if "--office365_1" in flags and (self.src.authmech or "").upper() != "XOAUTH2":
            raise ValueError("Office365 source requires XOAUTH2 (Basic Auth is blocked)")
        if "--office365_2" in flags and (self.dst.authmech or "").upper() != "XOAUTH2":
            raise ValueError("Office365 destination requires XOAUTH2 (Basic Auth is blocked)")
        return self


class JobOut(BaseModel):
    id: str
    created_at: int
    status: str
    started_at: Optional[int] = None
    ended_at: Optional[int] = None
    exit_code: Optional[int] = None
    error: Optional[str] = None
    transferred_messages: Optional[int] = None
    transferred_bytes: Optional[int] = None
    duration_seconds: Optional[int] = None
    src_user: Optional[str] = None
    src_host: Optional[str] = None
    dst_user: Optional[str] = None
    dst_host: Optional[str] = None
    dry_run: Optional[bool] = None


def _public_job(j) -> JobOut:
    params = j.params()
    src = params.get("src") or {}
    dst = params.get("dst") or {}
    return JobOut(
        id=j.id,
        created_at=j.created_at,
        status=j.status,
        started_at=j.started_at,
        ended_at=j.ended_at,
        exit_code=j.exit_code,
        error=j.error,
        transferred_messages=j.transferred_messages,
        transferred_bytes=j.transferred_bytes,
        duration_seconds=j.duration_seconds,
        src_user=src.get("user"),
        src_host=src.get("host"),
        dst_user=dst.get("user"),
        dst_host=dst.get("host"),
        dry_run=bool(params.get("dry_run")) if "dry_run" in params else None,
    )


def _parse_imapsync_stats(log_path) -> tuple[Optional[int], Optional[int]]:
    """
    Best-effort parser for imapsync summary lines.
    Returns (messages_transferred, bytes_transferred).
    """
    try:
        text = Path(log_path).read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None, None

    def last_int(patterns: list[str]) -> Optional[int]:
        for pat in patterns:
            m = list(re.finditer(pat, text, flags=re.IGNORECASE | re.MULTILINE))
            if m:
                try:
                    return int(m[-1].group(1))
                except Exception:
                    continue
        return None

    msgs = last_int(
        [
            r"Messages\s+transferred\s*[:=]\s*([0-9]+)",
            r"Transferred\s+messages\s*[:=]\s*([0-9]+)",
        ]
    )
    byt = last_int(
        [
            r"Total\s+bytes\s+transferred\s*:\s*([0-9]+)",
            r"Bytes\s+transferred\s*[:=]\s*([0-9]+)",
            r"Transferred\s+bytes\s*[:=]\s*([0-9]+)",
        ]
    )
    return msgs, byt


@app.post("/api/admin/jobs/reparse")
def admin_reparse_jobs(request: Request, limit: int = 200):
    require_admin(request)
    jobs = store.list_jobs(limit=limit)
    updated = 0
    for j in jobs:
        if j.transferred_bytes is not None or j.transferred_messages is not None:
            continue
        log_path = logs_dir / f"{j.id}.log"
        msgs, byt = _parse_imapsync_stats(log_path)
        if msgs is None and byt is None:
            continue
        store.set_metrics(j.id, msgs, byt)
        updated += 1
    return {"updated": updated}


class WhoAmIOut(BaseModel):
    username: str
    role: str


class HttpUserIn(BaseModel):
    username: str = Field(min_length=2, max_length=32, pattern=r"^[a-z0-9._-]{2,32}$")
    password: str = Field(min_length=8, max_length=128)
    role: str = Field(default="viewer", pattern="^(viewer|operator|admin)$")


class HttpUserOut(BaseModel):
    username: str
    role: str
    active: bool


async def _run_job(job_id: str, payload: JobCreateIn) -> None:
    async with sem:
        store.set_running(job_id)
        p = JobParams(
            src=ImapEndpoint(**payload.src.model_dump()),
            dst=ImapEndpoint(**payload.dst.model_dump()),
            dry_run=payload.dry_run,
            extra_flags=payload.extra_flags,
            folder=(payload.folder or None),
            skipfolder=(payload.skipfolder or None),
            maxage=payload.maxage,
            minage=payload.minage,
            maxsize=payload.maxsize,
            minsize=payload.minsize,
            extra_args=(payload.extra_args or "").strip(),
        )
        log_filename = f"{job_id}.log"
        args = build_imapsync_args(cfg.imapsync_bin, p, log_filename, tmp_dir=tmp_dir)
        exit_code, stderr = await run_imapsync(args, cwd=cfg.data_dir)
        log_path = logs_dir / f"{job_id}.log"
        msgs, byt = _parse_imapsync_stats(log_path)
        if exit_code == 0:
            store.set_done(job_id, "succeeded", exit_code, None)
        else:
            store.set_done(job_id, "failed", exit_code, (stderr or "")[:4000] or "imapsync failed")
        if msgs is not None or byt is not None:
            store.set_metrics(job_id, msgs, byt)


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "time": int(time.time()),
        "imapsync_bin": cfg.imapsync_bin,
    }


@app.get("/api/auth/whoami", response_model=WhoAmIOut)
def whoami(request: Request):
    username, role = _get_current_user(request)
    return WhoAmIOut(username=username, role=role)


class LoginIn(BaseModel):
    username: str = Field(min_length=2, max_length=32)
    password: str = Field(min_length=1, max_length=256)


@app.post("/api/auth/login", response_model=WhoAmIOut)
def login(payload: LoginIn, request: Request, response: Response):
    username = payload.username.strip().lower()
    if not store.verify_password(username, payload.password):
        raise HTTPException(status_code=401, detail="Invalid username or password")
    sid = store.create_session(username)
    # Cookie is used by the browser; no basic-auth popup.
    response.set_cookie(
        key=SESSION_COOKIE,
        value=sid,
        httponly=True,
        secure=True,
        samesite="strict",
        max_age=cfg.session_ttl_seconds,
        path="/",
    )
    u = store.get_user(username) or {"role": "viewer"}
    return WhoAmIOut(username=username, role=str(u.get("role") or "viewer"))


@app.post("/api/auth/logout")
def logout(request: Request, response: Response):
    sid = request.cookies.get(SESSION_COOKIE) or ""
    if sid:
        store.delete_session(sid)
    response.delete_cookie(key=SESSION_COOKIE, path="/")
    return {"ok": True}


@app.get("/api/admin/users", response_model=list[HttpUserOut])
def admin_list_users(request: Request):
    require_admin(request)
    out: list[HttpUserOut] = []
    for (u, role, active, _t) in store.list_users():
        out.append(HttpUserOut(username=u, role=role, active=active))
    return out


@app.post("/api/admin/users", response_model=HttpUserOut)
def admin_create_user(payload: HttpUserIn, request: Request):
    require_admin(request)
    username = payload.username.strip().lower()
    if username == cfg.admin_user:
        raise HTTPException(status_code=400, detail="Admin user already exists")
    store.ensure_user(username, payload.password, role=payload.role, active=True)
    return HttpUserOut(username=username, role=payload.role, active=True)


@app.delete("/api/admin/users/{username}")
def admin_delete_user(username: str, request: Request):
    require_admin(request)
    username = (username or "").strip().lower()
    if username == cfg.admin_user:
        raise HTTPException(status_code=400, detail="Cannot delete admin user")
    store.delete_role(username)
    return {"deleted": True}


class PasswordIn(BaseModel):
    password: str = Field(min_length=8, max_length=128)


class ChangeMyPasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=128)


@app.post("/api/auth/me/password")
def change_my_password(payload: ChangeMyPasswordIn, request: Request):
    username, _role = _get_current_user(request)
    if not store.verify_password(username, payload.current_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    store.set_password(username, payload.new_password)
    return {"ok": True}


@app.post("/api/admin/users/{username}/password")
def admin_reset_password(username: str, payload: PasswordIn, request: Request):
    require_admin(request)
    username = (username or "").strip().lower()
    if not username or username == cfg.admin_user:
        raise HTTPException(status_code=400, detail="Bad username")
    if not store.get_user(username):
        raise HTTPException(status_code=404, detail="User not found")
    store.set_password(username, payload.password)
    return {"ok": True}


class RoleIn(BaseModel):
    role: str = Field(pattern="^(viewer|operator|admin)$")


@app.post("/api/admin/users/{username}/role")
def admin_set_role(username: str, payload: RoleIn, request: Request):
    require_admin(request)
    username = (username or "").strip().lower()
    if username == cfg.admin_user:
        raise HTTPException(status_code=400, detail="Admin user role is fixed")
    store.set_role(username, payload.role)
    return {"ok": True}


@app.get("/api/jobs", response_model=list[JobOut])
def list_jobs(request: Request, limit: int = 50):
    _get_current_user(request)
    jobs = store.list_jobs(limit=limit)
    return [_public_job(j) for j in jobs]


@app.get("/api/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str, request: Request):
    _get_current_user(request)
    j = store.get_job(job_id)
    if not j:
        raise HTTPException(status_code=404, detail="Not found")
    return _public_job(j)


@app.get("/api/jobs/{job_id}/log")
def get_job_log(job_id: str, request: Request):
    _get_current_user(request)
    j = store.get_job(job_id)
    if not j:
        raise HTTPException(status_code=404, detail="Not found")
    log = logs_dir / f"{job_id}.log"
    if not log.exists():
        raise HTTPException(status_code=404, detail="Log not found")
    return PlainTextResponse(log.read_text(encoding="utf-8", errors="replace"))


@app.post("/api/jobs", response_model=JobOut)
async def create_job(payload: JobCreateIn, request: Request):
    require_operator(request)
    job_id = secrets.token_urlsafe(10)
    # Persist a redacted copy of the job params (avoid storing IMAP passwords in sqlite).
    params = payload.model_dump()
    try:
        if isinstance(params.get("src"), dict):
            for k in ("password", "oauth_access_token", "oauth_direct"):
                if k in params["src"] and params["src"].get(k):
                    params["src"][k] = "********"
        if isinstance(params.get("dst"), dict):
            for k in ("password", "oauth_access_token", "oauth_direct"):
                if k in params["dst"] and params["dst"].get(k):
                    params["dst"][k] = "********"
    except Exception:
        pass
    store.create_job(job_id, params)
    asyncio.create_task(_run_job(job_id, payload))
    j = store.get_job(job_id)
    return _public_job(j)
