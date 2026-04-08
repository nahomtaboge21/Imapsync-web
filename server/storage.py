from __future__ import annotations

import json
import sqlite3
import time
import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional


@dataclass(frozen=True)
class Job:
    id: str
    created_at: int
    status: str  # queued|running|succeeded|failed|stopped
    params_json: str
    started_at: Optional[int]
    ended_at: Optional[int]
    exit_code: Optional[int]
    error: Optional[str]
    transferred_messages: Optional[int] = None
    transferred_bytes: Optional[int] = None
    duration_seconds: Optional[int] = None

    def params(self) -> dict[str, Any]:
        return json.loads(self.params_json or "{}")


class Storage:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self) -> None:
        with self._conn() as c:
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    created_at INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    params_json TEXT NOT NULL,
                    started_at INTEGER,
                    ended_at INTEGER,
                    exit_code INTEGER,
                    error TEXT,
                    transferred_messages INTEGER,
                    transferred_bytes INTEGER,
                    duration_seconds INTEGER
                )
                """
            )
            cols = {r["name"] for r in c.execute("PRAGMA table_info(jobs)").fetchall()}
            if "transferred_messages" not in cols:
                c.execute("ALTER TABLE jobs ADD COLUMN transferred_messages INTEGER")
            if "transferred_bytes" not in cols:
                c.execute("ALTER TABLE jobs ADD COLUMN transferred_bytes INTEGER")
            if "duration_seconds" not in cols:
                c.execute("ALTER TABLE jobs ADD COLUMN duration_seconds INTEGER")
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    username TEXT PRIMARY KEY,
                    role TEXT NOT NULL,
                    active INTEGER NOT NULL,
                    salt_b64 TEXT NOT NULL,
                    pw_hash_b64 TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                )
                """
            )
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    last_seen INTEGER NOT NULL
                )
                """
            )
            # Backward compatibility: older versions had user_roles, keep it if present but unused.
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS user_roles (
                    username TEXT PRIMARY KEY,
                    role TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                )
                """
            )

    def create_job(self, job_id: str, params: dict[str, Any]) -> None:
        now = int(time.time())
        with self._conn() as c:
            c.execute(
                "INSERT INTO jobs (id, created_at, status, params_json) VALUES (?,?,?,?)",
                (job_id, now, "queued", json.dumps(params)),
            )

    def list_jobs(self, limit: int = 50) -> list[Job]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._row_to_job(r) for r in rows]

    def get_job(self, job_id: str) -> Optional[Job]:
        with self._conn() as c:
            row = c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return self._row_to_job(row) if row else None

    def set_running(self, job_id: str) -> None:
        now = int(time.time())
        with self._conn() as c:
            c.execute(
                "UPDATE jobs SET status=?, started_at=? WHERE id=?",
                ("running", now, job_id),
            )

    def set_done(self, job_id: str, status: str, exit_code: Optional[int], error: Optional[str]) -> None:
        now = int(time.time())
        with self._conn() as c:
            c.execute(
                "UPDATE jobs SET status=?, ended_at=?, exit_code=?, error=? WHERE id=?",
                (status, now, exit_code, error, job_id),
            )
        self.finalize_duration(job_id)

    def set_metrics(self, job_id: str, transferred_messages: Optional[int], transferred_bytes: Optional[int]) -> None:
        with self._conn() as c:
            c.execute(
                "UPDATE jobs SET transferred_messages=?, transferred_bytes=? WHERE id=?",
                (transferred_messages, transferred_bytes, job_id),
            )

    def finalize_duration(self, job_id: str) -> None:
        with self._conn() as c:
            row = c.execute("SELECT started_at, ended_at FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                return
            started_at = row["started_at"]
            ended_at = row["ended_at"]
            if not started_at or not ended_at:
                return
            dur = int(ended_at) - int(started_at)
            c.execute("UPDATE jobs SET duration_seconds=? WHERE id=?", (dur if dur >= 0 else 0, job_id))

    def set_queued(self, job_id: str) -> None:
        with self._conn() as c:
            c.execute("UPDATE jobs SET status=? WHERE id=?", ("queued", job_id))

    def get_role(self, username: str) -> Optional[str]:
        u = self.get_user(username)
        return u["role"] if u else None

    def set_role(self, username: str, role: str) -> None:
        with self._conn() as c:
            c.execute("UPDATE users SET role=?, updated_at=? WHERE username=?", (role, int(time.time()), username))

    def delete_role(self, username: str) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM users WHERE username=?", (username,))
            c.execute("DELETE FROM sessions WHERE username=?", (username,))

    def list_roles(self) -> list[tuple[str, str, int]]:
        with self._conn() as c:
            rows = c.execute("SELECT username, role, updated_at FROM users ORDER BY username ASC").fetchall()
        return [(str(r["username"]), str(r["role"]), int(r["updated_at"])) for r in rows]

    def get_user(self, username: str) -> Optional[dict[str, Any]]:
        with self._conn() as c:
            row = c.execute(
                "SELECT username, role, active, salt_b64, pw_hash_b64, created_at, updated_at FROM users WHERE username=?",
                (username,),
            ).fetchone()
        return dict(row) if row else None

    @staticmethod
    def _hash_password(password: str, salt: bytes) -> bytes:
        # PBKDF2-HMAC-SHA256: stable, no external deps.
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000, dklen=32)

    def set_password(self, username: str, password: str) -> None:
        salt = secrets.token_bytes(16)
        pw_hash = self._hash_password(password, salt)
        now = int(time.time())
        with self._conn() as c:
            c.execute(
                "UPDATE users SET salt_b64=?, pw_hash_b64=?, updated_at=? WHERE username=?",
                (
                    base64.b64encode(salt).decode("ascii"),
                    base64.b64encode(pw_hash).decode("ascii"),
                    now,
                    username,
                ),
            )

    def ensure_user(self, username: str, password: str, role: str, active: bool = True) -> None:
        now = int(time.time())
        salt = secrets.token_bytes(16)
        pw_hash = self._hash_password(password, salt)
        with self._conn() as c:
            c.execute(
                "INSERT OR IGNORE INTO users (username, role, active, salt_b64, pw_hash_b64, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                (
                    username,
                    role,
                    1 if active else 0,
                    base64.b64encode(salt).decode("ascii"),
                    base64.b64encode(pw_hash).decode("ascii"),
                    now,
                    now,
                ),
            )

    def list_users(self) -> list[tuple[str, str, bool, int]]:
        with self._conn() as c:
            rows = c.execute("SELECT username, role, active, updated_at FROM users ORDER BY username ASC").fetchall()
        return [(str(r["username"]), str(r["role"]), bool(r["active"]), int(r["updated_at"])) for r in rows]

    def verify_password(self, username: str, password: str) -> bool:
        u = self.get_user(username)
        if not u or not int(u.get("active") or 0):
            return False
        salt = base64.b64decode(u["salt_b64"])
        want = base64.b64decode(u["pw_hash_b64"])
        got = self._hash_password(password, salt)
        return hmac.compare_digest(got, want)

    def create_session(self, username: str) -> str:
        now = int(time.time())
        sid = secrets.token_urlsafe(32)
        with self._conn() as c:
            c.execute(
                "INSERT INTO sessions (session_id, username, created_at, last_seen) VALUES (?,?,?,?)",
                (sid, username, now, now),
            )
        return sid

    def get_session_user(self, session_id: str, ttl_seconds: int) -> Optional[str]:
        now = int(time.time())
        with self._conn() as c:
            row = c.execute(
                "SELECT username, created_at, last_seen FROM sessions WHERE session_id=?",
                (session_id,),
            ).fetchone()
            if not row:
                return None
            created = int(row["created_at"])
            last_seen = int(row["last_seen"])
            if (now - created) > ttl_seconds:
                c.execute("DELETE FROM sessions WHERE session_id=?", (session_id,))
                return None
            # Update last_seen (best-effort).
            if (now - last_seen) > 30:
                c.execute("UPDATE sessions SET last_seen=? WHERE session_id=?", (now, session_id))
            return str(row["username"])

    def delete_session(self, session_id: str) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM sessions WHERE session_id=?", (session_id,))

    @staticmethod
    def _row_to_job(row: sqlite3.Row) -> Job:
        return Job(
            id=row["id"],
            created_at=row["created_at"],
            status=row["status"],
            params_json=row["params_json"],
            started_at=row["started_at"],
            ended_at=row["ended_at"],
            exit_code=row["exit_code"],
            error=row["error"],
            transferred_messages=row["transferred_messages"] if "transferred_messages" in row.keys() else None,
            transferred_bytes=row["transferred_bytes"] if "transferred_bytes" in row.keys() else None,
            duration_seconds=row["duration_seconds"] if "duration_seconds" in row.keys() else None,
        )
