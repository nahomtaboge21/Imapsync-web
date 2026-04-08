from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(frozen=True)
class Config:
    data_dir: Path
    imapsync_bin: str
    max_workers: int
    admin_user: str
    admin_password: str
    session_ttl_seconds: int


def load_config() -> Config:
    data_dir = Path(os.environ.get("IMAPSYNC_UI_DATA_DIR", "/var/lib/imapsyc-ui")).expanduser()
    imapsync_bin = os.environ.get("IMAPSYNC_BIN", "/usr/bin/imapsync")
    max_workers = int(os.environ.get("IMAPSYNC_UI_MAX_WORKERS", "2"))
    admin_user = os.environ.get("IMAPSYNC_UI_ADMIN_USER", "zgadmin").strip() or "zgadmin"
    admin_password = os.environ.get("IMAPSYNC_UI_ADMIN_PASSWORD", "").strip()
    session_ttl_seconds = int(os.environ.get("IMAPSYNC_UI_SESSION_TTL", "43200"))  # 12h
    return Config(
        data_dir=data_dir,
        imapsync_bin=imapsync_bin,
        max_workers=max_workers,
        admin_user=admin_user,
        admin_password=admin_password,
        session_ttl_seconds=session_ttl_seconds,
    )
