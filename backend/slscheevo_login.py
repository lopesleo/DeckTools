"""First-time SLScheevo login, driven from the DeckTools UI.

SLScheevo needs one interactive Steam login; after that it keeps an encrypted
refresh token and runs silently. Instead of asking the user to open Konsole,
this runs SLScheevo in a pseudo-terminal with the username and password in
its environment (STEAMUSERNAME / STEAMPASSWORD, which SLScheevo reads), and
answers the Steam Guard question with what the user types in the UI.

The password only lives in the child's environment for the length of the
login; nothing here writes it anywhere.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import threading
import time
from typing import Any, Dict, Optional

try:
    import decky  # type: ignore
    logger = decky.logger
except ImportError:
    import logging
    logger = logging.getLogger("decktools")

LOGIN_TIMEOUT = 300  # seconds before an unanswered login is given up

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

LOGIN_STATE: Dict[str, Any] = {"status": "idle"}
_PROC: Dict[str, Any] = {}
_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Pure: what is SLScheevo asking for?
# ---------------------------------------------------------------------------

def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text).replace("\r", "")


def classify_output(text: str) -> Optional[Dict[str, Any]]:
    """Read SLScheevo's output since our last answer and say what it wants.

    Returns None while nothing needs the user, else one of:
      {"status": "need_code", "kind": "app"|"email", "retry": bool}
      {"status": "logged_in"}
      {"status": "failed", "errorCode": ...}
    """
    t = strip_ansi(text)
    if "Saved encrypted login token" in t or "Logged into Steam successfully" in t:
        return {"status": "logged_in"}
    if "Invalid password" in t or "Enter password for" in t:
        return {"status": "failed", "errorCode": "wrong_password"}
    if "Keep retrying?" in t:
        return {"status": "failed", "errorCode": "steam_unavailable"}
    if "Couldn't find a supported auth type" in t:
        return {"status": "failed", "errorCode": "unsupported_guard"}
    retry = "Invalid auth code" in t or "Unauthenticated" in t
    if "emailed to you" in t:
        return {"status": "need_code", "kind": "email", "retry": retry}
    if "Steam Guard code" in t or "confirm Steam Guard on your device" in t:
        return {"status": "need_code", "kind": "app", "retry": retry}
    return None


# ---------------------------------------------------------------------------
# Process handling
# ---------------------------------------------------------------------------

def _set(**fields: Any) -> None:
    with _LOCK:
        LOGIN_STATE.update(fields)


def _reader(proc: subprocess.Popen, master: int, appid: int) -> None:
    import select

    pending = ""      # output since our last answer: where the next question shows up
    deadline = time.time() + LOGIN_TIMEOUT
    while True:
        if time.time() > deadline and LOGIN_STATE.get("status") != "logged_in":
            _set(status="failed", errorCode="timeout")
            _kill(proc)
            break
        try:
            ready, _, _ = select.select([master], [], [], 1.0)
        except (OSError, ValueError):
            break
        if not ready:
            if proc.poll() is not None:
                break
            continue
        try:
            chunk = os.read(master, 4096)
        except OSError:  # EIO: the child closed the terminal
            break
        if not chunk:
            break
        text = chunk.decode("utf-8", errors="replace")
        with _LOCK:
            pending = (text if _PROC.pop("reset", False) else pending + text)[-8192:]
        if LOGIN_STATE.get("status") in ("failed",):
            continue
        verdict = classify_output(pending)
        if not verdict:
            continue
        if verdict["status"] == "failed":
            _set(**verdict)
            if verdict["errorCode"] == "steam_unavailable":
                _write(master, "n")
            else:
                _kill(proc)
        elif verdict["status"] == "logged_in":
            if LOGIN_STATE.get("status") != "logged_in":
                _set(status="logged_in", progress="", errorCode="")
        elif LOGIN_STATE.get("status") not in ("logged_in",):
            _set(status="need_code", kind=verdict["kind"], retry=verdict["retry"])

    rc = proc.wait()
    try:
        os.close(master)
    except OSError:
        pass
    status = LOGIN_STATE.get("status")
    if status != "failed" and rc == 0:
        _fix_ownership(appid)
        _set(status="done", exitCode=rc)
    elif status != "failed":
        _set(status="failed", errorCode="login_failed", exitCode=rc)
    with _LOCK:
        _PROC.clear()
    logger.info(f"DeckTools: SLScheevo login finished: {LOGIN_STATE.get('status')} (exit {rc})")


def _fix_ownership(appid: int) -> None:
    """Files SLScheevo just wrote belong to the user, not root."""
    try:
        from paths import get_steam_appcache_stats_dir, user_owner

        stats_dir = get_steam_appcache_stats_dir()
        if stats_dir:
            subprocess.run(["chown", "-R", user_owner(), stats_dir], timeout=30, capture_output=True)
    except Exception as exc:
        logger.warning(f"DeckTools: chown after SLScheevo login failed: {exc}")


def _write(master: int, text: str) -> None:
    with _LOCK:
        _PROC["reset"] = True
    os.write(master, (text + "\n").encode("utf-8"))


def _kill(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Public API (called from main.py)
# ---------------------------------------------------------------------------

def start_login(username: str, password: str, appid: int) -> Dict[str, Any]:
    """Run SLScheevo's first login for ``appid`` (it generates that game's
    achievements right after logging in)."""
    import pty
    import termios

    from achievements import slscheevo_command, slscheevo_env
    from paths import find_slscheevo_binary

    username = str(username or "").strip()
    if not username or not password:
        return {"success": False, "errorCode": "missing_credentials"}
    if _PROC:
        return {"success": False, "errorCode": "already_running"}
    binary = find_slscheevo_binary()
    if not binary:
        return {"success": False, "errorCode": "not_installed"}

    env = slscheevo_env()
    env["STEAMUSERNAME"] = username
    env["STEAMPASSWORD"] = password
    cmd = slscheevo_command(binary, appid, silent=False) + ["--login", username, "--noclear"]

    try:
        master, slave = pty.openpty()
    except OSError:
        return {"success": False, "errorCode": "start_failed"}
    try:
        attributes = termios.tcgetattr(slave)
        attributes[3] &= ~termios.ECHO
        termios.tcsetattr(slave, termios.TCSANOW, attributes)
        proc = subprocess.Popen(
            cmd, stdin=slave, stdout=slave, stderr=slave,
            cwd=os.path.dirname(binary), env=env, start_new_session=True, close_fds=True,
        )
    except Exception as exc:
        os.close(master)
        os.close(slave)
        logger.error(f"DeckTools: could not start SLScheevo login: {exc}")
        return {"success": False, "errorCode": "start_failed"}
    finally:
        env.pop("STEAMPASSWORD", None)
    os.close(slave)

    with _LOCK:
        LOGIN_STATE.clear()
        LOGIN_STATE.update(status="running", appid=int(appid))
        _PROC.clear()
        _PROC.update(proc=proc, master=master)
    threading.Thread(target=_reader, args=(proc, master, int(appid)), daemon=True).start()
    return {"success": True}


def submit_code(code: str) -> Dict[str, Any]:
    """Answer the Steam Guard question. An empty code means "approved in the app"."""
    master = _PROC.get("master")
    if master is None or LOGIN_STATE.get("status") != "need_code":
        return {"success": False, "errorCode": "not_waiting"}
    _set(status="running", retry=False)
    try:
        _write(master, str(code or "").strip())
    except OSError:
        return {"success": False, "errorCode": "not_waiting"}
    return {"success": True}


def cancel_login() -> Dict[str, Any]:
    proc = _PROC.get("proc")
    if proc is not None and proc.poll() is None:
        _set(status="failed", errorCode="cancelled")
        _kill(proc)
    return {"success": True}


def login_status() -> Dict[str, Any]:
    with _LOCK:
        out = {"success": True, **LOGIN_STATE}
    return out
