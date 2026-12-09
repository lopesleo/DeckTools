"""lua.tools session: sign in with the six-character login code, refresh, clear.

lua.tools (where the LuaTools fixes moved) lists fixes publicly but hands out
download links only to signed-in users.  Its sign-in is Discord OAuth; in Game
Mode the workable path is the login *code*: the user signs in on lua.tools from
a phone or PC, gets a six-character code, and types it here.  The code is
redeemed for a Supabase session, stored in ``data/lua_tools_auth.json``
(mode 600) and refreshed when it is about to expire.

Adapted from luatools-moon (https://github.com/swwayps/luatools-moon),
``lua_tools_auth.lua``, licensed AGPL-3.0.  This file is distributed under
the same license; see LICENSE.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from typing import Any, Dict, Optional, Tuple

from http_client import ensure_http_client
from paths import data_path

try:
    import decky  # type: ignore
    logger = decky.logger
except ImportError:
    import logging
    logger = logging.getLogger("decktools")

API_BASE_URL = "https://lua.tools"
SUPABASE_URL = "https://db.lua.tools"
# Supabase's public "anon" key for lua.tools: it ships in their web client and
# only identifies the project; every request still needs the user's session.
SUPABASE_ANON_KEY = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJpYXQiOjE3NzYwMzkzNzYsImV4cCI6MTg5MzQ1NjAwMCwicm9sZSI6ImFub24iLCJpc3MiOiJzdXBhYmFzZSJ9."
    "f_-K38u3odjltP-g_67FVmG32Vg-_-k-lNBvIaVUVBM"
)
SESSION_FILE = "lua_tools_auth.json"
REFRESH_MARGIN = 120  # seconds before expiry a token is refreshed

_CODE_RE = re.compile(r"^[A-Z0-9]{6}$")


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def normalize_code(value: str) -> Optional[str]:
    """The login code upper-cased, or None if it is not six letters/digits."""
    code = str(value or "").strip().upper()
    return code if _CODE_RE.match(code) else None


def redeem_error(status: Optional[int]) -> str:
    if status == 410:
        return "expired_code"
    if status in (400, 404):
        return "invalid_code"
    if status == 429:
        return "rate_limited"
    return "service_unavailable"


def valid_session(session: Any) -> bool:
    return (isinstance(session, dict)
            and isinstance(session.get("access_token"), str) and bool(session["access_token"])
            and isinstance(session.get("refresh_token"), str) and bool(session["refresh_token"]))


def public_status(session: Dict) -> Dict:
    """What the UI may see: never a token."""
    user = session.get("user") if isinstance(session.get("user"), dict) else {}
    meta = user.get("user_metadata") if isinstance(user.get("user_metadata"), dict) else {}
    name = (meta.get("full_name") or meta.get("name") or meta.get("user_name")
            or meta.get("preferred_username") or "")
    return {"success": True, "configured": True, "username": str(name)}


# ---------------------------------------------------------------------------
# Session storage
# ---------------------------------------------------------------------------

def _load() -> Optional[Dict]:
    try:
        with open(data_path(SESSION_FILE), "r", encoding="utf-8") as handle:
            session = json.load(handle)
        return session if valid_session(session) else None
    except Exception:
        return None


def _save(session: Dict) -> bool:
    path = data_path(SESSION_FILE)
    tmp = path + ".tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(session, handle)
        os.replace(tmp, path)
        os.chmod(path, 0o600)
        return True
    except Exception as exc:
        logger.warning(f"DeckTools: could not save lua.tools session: {exc}")
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


def _remove() -> bool:
    try:
        os.remove(data_path(SESSION_FILE))
    except FileNotFoundError:
        pass
    except OSError:
        return False
    return True


async def _io(func, *args):
    return await asyncio.get_running_loop().run_in_executor(None, func, *args)


def _supabase_headers() -> Dict[str, str]:
    return {"Content-Type": "application/json", "apikey": SUPABASE_ANON_KEY}


def _stamp(session: Dict) -> Dict:
    try:
        lifetime = float(session.get("expires_in") or 3600)
    except (TypeError, ValueError):
        lifetime = 3600
    session["expires_at"] = time.time() + lifetime
    return session


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def sign_in_with_code(raw_code: str) -> Dict:
    code = normalize_code(raw_code)
    if not code:
        return {"success": False, "errorCode": "invalid_code"}
    client = await ensure_http_client("lua.tools login")
    try:
        redeem = await client.post(f"{API_BASE_URL}/api/auth/code/redeem",
                                   json_body={"code": code}, timeout=30)
    except Exception as exc:
        logger.warning(f"DeckTools: lua.tools code redeem failed: {exc}")
        return {"success": False, "errorCode": "service_unavailable"}
    if redeem.status_code != 200:
        return {"success": False, "errorCode": redeem_error(redeem.status_code)}
    try:
        token = redeem.json().get("token")
    except Exception:
        token = None
    if not isinstance(token, str) or not token:
        return {"success": False, "errorCode": "invalid_response"}

    try:
        verified = await client.post(f"{SUPABASE_URL}/auth/v1/verify",
                                     json_body={"type": "magiclink", "token_hash": token},
                                     headers=_supabase_headers(), timeout=30)
        session = verified.json() if verified.status_code == 200 else None
    except Exception:
        session = None
    if not valid_session(session):
        return {"success": False, "errorCode": "verification_failed"}
    if not await _io(_save, _stamp(session)):
        return {"success": False, "errorCode": "storage_failed"}
    return public_status(session)


async def get_valid_access_token() -> Tuple[Optional[str], str]:
    """(token, "") or (None, error code).  Refreshes and persists when needed."""
    session = await _io(_load)
    if not session:
        return None, "not_signed_in"
    try:
        expires_at = float(session.get("expires_at") or 0)
    except (TypeError, ValueError):
        expires_at = 0
    if expires_at > time.time() + REFRESH_MARGIN:
        return session["access_token"], ""

    client = await ensure_http_client("lua.tools refresh")
    try:
        resp = await client.post(f"{SUPABASE_URL}/auth/v1/token?grant_type=refresh_token",
                                 json_body={"refresh_token": session["refresh_token"]},
                                 headers=_supabase_headers(), timeout=30)
    except Exception:
        # Network trouble is not a dead session: keep it for the next try.
        return None, "service_unavailable"
    if resp.status_code != 200:
        await _io(_remove)
        return None, "session_expired"
    try:
        refreshed = resp.json()
    except Exception:
        refreshed = None
    if not isinstance(refreshed, dict) or not refreshed.get("access_token"):
        await _io(_remove)
        return None, "session_expired"
    refreshed.setdefault("refresh_token", session["refresh_token"])
    if not refreshed.get("refresh_token"):
        refreshed["refresh_token"] = session["refresh_token"]
    if not isinstance(refreshed.get("user"), dict):
        refreshed["user"] = session.get("user")
    if not await _io(_save, _stamp(refreshed)):
        return None, "storage_failed"
    return refreshed["access_token"], ""


async def get_status() -> Dict:
    session = await _io(_load)
    if not session:
        return {"success": True, "configured": False}
    token, error = await get_valid_access_token()
    if not token:
        if error == "service_unavailable":
            return {**public_status(session), "errorCode": error}
        return {"success": True, "configured": False, "errorCode": error}
    return public_status(await _io(_load) or session)


async def clear() -> Dict:
    if not await _io(_remove):
        return {"success": False, "configured": True, "error": "Could not remove the lua.tools session."}
    return {"success": True, "configured": False}


async def forget_session() -> None:
    """Drop a session the server just rejected (HTTP 401)."""
    await _io(_remove)
