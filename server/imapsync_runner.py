from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
import shlex


@dataclass(frozen=True)
class ImapEndpoint:
    host: str
    port: int
    user: str
    password: str
    ssl_mode: str  # ssl|tls|none
    authmech: str
    oauth_access_token: Optional[str] = None
    oauth_direct: Optional[str] = None
    authuser: Optional[str] = None
    proxyauth: bool = False


@dataclass(frozen=True)
class JobParams:
    src: ImapEndpoint
    dst: ImapEndpoint
    dry_run: bool
    extra_flags: list[str]
    folder: Optional[str] = None
    skipfolder: Optional[str] = None
    maxage: Optional[int] = None
    minage: Optional[int] = None
    maxsize: Optional[int] = None
    minsize: Optional[int] = None
    extra_args: str = ""


def _ssl_flags(mode: str, which: str) -> list[str]:
    if mode == "ssl":
        return [f"--ssl{which}"]
    if mode == "tls":
        return [f"--tls{which}"]
    return []


def _append_safe_extra_args(args: list[str], extra_args: str) -> None:
    """
    Parse an imapsync CLI fragment and append only allowlisted options.

    This is NOT a generic pass-through: it blocks options that can execute commands
    or write arbitrary files/paths on the server.
    """
    if not extra_args:
        return
    tokens = shlex.split(extra_args, posix=True)
    if not tokens:
        return

    # Flags with no value
    flags = {
        "--subscribed",
        "--subscribe",
        "--subscribeall",
        "--automap",
        "--nofoldersizes",
        "--nofoldersizesatend",
        "--noabletosearch",
        "--syncinternaldates",
        "--idatefromheader",
        "--noresyncflags",
        "--resyncflags",
        "--debug",
        "--debugfolders",
        "--debugflags",
        "--debugssl",
        "--justfolders",
        "--justfoldersizes",
        "--justconnect",
        "--justlogin",
        "--nossl1",
        "--nossl2",
        "--notls1",
        "--notls2",
    }

    # Options with a following value token
    str_opts = {
        "--include",
        "--exclude",
        "--regextrans2",
        "--regexmess",
        "--regexflag",
        "--skipmess",
        "--useheader",
        "--search",
        "--search1",
        "--search2",
        "--prefix1",
        "--prefix2",
        "--sep1",
        "--sep2",
    }

    int_opts = {
        "--timeout1",
        "--timeout2",
        "--maxlinelength",
        "--errorsmax",
        "--maxmessagespersecond",
        "--maxbytespersecond",
        "--maxbytesafter",
        "--maxsleep",
        "--exitwhenover",
    }

    # Options with a special value format
    kv_opts = {"--f1f2"}  # expects str1=str2

    # Explicitly block dangerous options even if user tries to pass them.
    blocked_prefixes = (
        "--pipemess",
        "--cmd",
        "--passwordcmd",
        "--passfile",
        "--logfile",
        "--logdir",
        "--tmpdir",
        "--pidfile",
        "--pidfilelocking",
        "--abort",
    )

    i = 0
    while i < len(tokens):
        t = tokens[i]
        if not t.startswith("--"):
            raise ValueError(f"Unexpected token '{t}'. Extra options must start with --")
        if any(t.startswith(p) for p in blocked_prefixes):
            raise ValueError(f"Option '{t}' is not allowed in Extra Options")
        if t in flags:
            args.append(t)
            i += 1
            continue
        if t in str_opts:
            if i + 1 >= len(tokens):
                raise ValueError(f"Missing value for {t}")
            v = tokens[i + 1]
            if not v or len(v) > 2048 or "\n" in v or "\r" in v:
                raise ValueError(f"Bad value for {t}")
            args += [t, v]
            i += 2
            continue
        if t in int_opts:
            if i + 1 >= len(tokens):
                raise ValueError(f"Missing value for {t}")
            v = tokens[i + 1]
            try:
                iv = int(v)
            except Exception:
                raise ValueError(f"Bad integer for {t}")
            if iv < 0 or iv > 2_147_483_647:
                raise ValueError(f"Out of range value for {t}")
            args += [t, str(iv)]
            i += 2
            continue
        if t in kv_opts:
            if i + 1 >= len(tokens):
                raise ValueError(f"Missing value for {t}")
            v = tokens[i + 1]
            if "=" not in v or len(v) > 2048:
                raise ValueError(f"Bad value for {t}, expected str1=str2")
            args += [t, v]
            i += 2
            continue

        raise ValueError(f"Unsupported extra option: {t}")


def build_imapsync_args(bin_path: str, p: JobParams, log_filename: str, tmp_dir: Path) -> list[str]:
    # NOTE: passwords are passed on the CLI. For real production, prefer --passfile1/2.
    args: list[str] = [bin_path]
    pw1 = p.src.password
    if (p.src.authmech or "").upper() == "XOAUTH2" and not pw1:
        pw1 = "x"
    args += ["--host1", p.src.host, "--port1", str(p.src.port), "--user1", p.src.user, "--password1", pw1]
    args += _ssl_flags(p.src.ssl_mode, "1")
    if p.src.authmech and p.src.authmech != "LOGIN":
        args += ["--authmech1", p.src.authmech]
    if p.src.authuser:
        args += ["--authuser1", str(p.src.authuser)]
    if p.src.proxyauth:
        args += ["--proxyauth1"]
    if (p.src.authmech or "").upper() == "XOAUTH2":
        if p.src.oauth_direct:
            args += ["--oauthdirect1", str(p.src.oauth_direct)]
        elif p.src.oauth_access_token:
            args += ["--oauthaccesstoken1", str(p.src.oauth_access_token)]

    pw2 = p.dst.password
    if (p.dst.authmech or "").upper() == "XOAUTH2" and not pw2:
        pw2 = "x"
    args += ["--host2", p.dst.host, "--port2", str(p.dst.port), "--user2", p.dst.user, "--password2", pw2]
    args += _ssl_flags(p.dst.ssl_mode, "2")
    if p.dst.authmech and p.dst.authmech != "LOGIN":
        args += ["--authmech2", p.dst.authmech]
    if p.dst.authuser:
        args += ["--authuser2", str(p.dst.authuser)]
    if p.dst.proxyauth:
        args += ["--proxyauth2"]
    if (p.dst.authmech or "").upper() == "XOAUTH2":
        if p.dst.oauth_direct:
            args += ["--oauthdirect2", str(p.dst.oauth_direct)]
        elif p.dst.oauth_access_token:
            args += ["--oauthaccesstoken2", str(p.dst.oauth_access_token)]

    if p.folder:
        args += ["--folder", str(p.folder)]
    if p.skipfolder:
        args += ["--skipfolder", str(p.skipfolder)]
    if p.maxage is not None:
        args += ["--maxage", str(int(p.maxage))]
    if p.minage is not None:
        args += ["--minage", str(int(p.minage))]
    if p.maxsize is not None:
        args += ["--maxsize", str(int(p.maxsize))]
    if p.minsize is not None:
        args += ["--minsize", str(int(p.minsize))]

    if p.dry_run:
        args += ["--dry"]

    # Allowlisted flags only (defense-in-depth against command injection).
    allow = {"--delete2", "--delete1", "--useuid", "--fast", "--subscribed", "--noauthmd5", "--gmail1", "--gmail2", "--office365_1", "--office365_2"}
    args += [f for f in p.extra_flags if f in allow]

    _append_safe_extra_args(args, p.extra_args)

    # Ensure a writable temp dir and a server-side logfile.
    # imapsync always writes logs under LOG_imapsync/ relative to the current directory,
    # so we pass a filename (not an absolute path) and run the process with cwd set.
    args += ["--tmpdir", str(tmp_dir)]
    args += ["--logfile", log_filename]
    return args


async def run_imapsync(args: list[str], cwd: Path) -> tuple[int, Optional[str]]:
    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=str(cwd),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, err = await proc.communicate()
    stderr = err.decode("utf-8", errors="replace") if err else None
    return int(proc.returncode or 0), stderr
