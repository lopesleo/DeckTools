"""Fix catalogues: lua.tools and Ryuu, merged into one list per game.

* lua.tools — ``GET /api/denuvo/fixes?appid=`` is public; a download link
  comes from ``/api/denuvo/download`` with the user's session
  (``lua_tools_auth``).  The link is a short-lived presigned URL, so the
  backend resolves it itself and never takes a URL from the frontend.
* Ryuu — ``generator.ryuu.lol/files/fixes.json`` lists every fix; the file
  needs the user's Ryuu session cookie (the same one manifests use).  The
  catalogue is cached in ``data/ryuu_fixes.json`` for six hours and a stale
  copy is used when the site is unreachable.

Hypervisor/"denuvowo" fixes are dropped: they need preparation on Windows and
do not run under Proton.

Classification adapted from luatools-moon (https://github.com/swwayps/luatools-moon),
``lua_tools_fixes.lua``, licensed AGPL-3.0.  This file is distributed under the
same license; see LICENSE.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from http_client import ensure_http_client
from paths import data_path

try:
    import decky  # type: ignore
    logger = decky.logger
except ImportError:
    import logging
    logger = logging.getLogger("decktools")

LUA_TOOLS_API = "https://lua.tools"
RYUU_CATALOG_URL = "https://generator.ryuu.lol/files/fixes.json"
RYUU_FIX_PREFIX = "https://generator.ryuu.lol/fixes/"
RYUU_CACHE_FILE = "ryuu_fixes.json"
RYUU_CACHE_TTL = 6 * 3600

# Lower shows first.
CATEGORY_RANK = {"voices38": 10, "bypass": 20, "online_fix": 30, "freetp": 40, "other": 50}

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


# ---------------------------------------------------------------------------
# Pure parsing
# ---------------------------------------------------------------------------

def _tag_text(entry: Dict) -> str:
    parts = [str(entry.get("title") or "")]
    for tag in entry.get("tags") or []:
        if isinstance(tag, dict):
            parts += [str(tag.get("slug") or ""), str(tag.get("name") or "")]
        else:
            parts.append(str(tag))
    for badge in entry.get("badges") or []:
        parts.append(str(badge))
    return " ".join(parts).lower()


def classify(entry: Dict) -> str:
    """voices38 / bypass / online_fix / freetp / denuvowo / other."""
    text = _tag_text(entry)
    if "voices38" in text:
        return "voices38"
    if "bypass" in text:
        return "bypass"
    if "online-fix" in text or "online fix" in text or "onlinefix" in text or re.search(r"\bonline\b", text):
        return "online_fix"
    if "freetp" in text or "free tp" in text:
        return "freetp"
    if "denuvowo" in text or "hypervisor" in text:
        return "denuvowo"
    return "other"


def _tag_names(entry: Dict) -> List[str]:
    names = []
    for tag in entry.get("tags") or []:
        name = tag.get("name") if isinstance(tag, dict) else tag
        if name and str(name) not in names:
            names.append(str(name))
    for badge in entry.get("badges") or []:
        if badge and str(badge) not in names:
            names.append(str(badge))
    return names


def parse_lua_tools(payload: Any) -> List[Dict]:
    """Usable fixes from a lua.tools /api/denuvo/fixes response."""
    out = []
    if not isinstance(payload, dict):
        return out
    for order, entry in enumerate(payload.get("fixes") or []):
        if not isinstance(entry, dict) or entry.get("hasFix") is not True:
            continue
        fix_id = str(entry.get("id") or "").lower()
        if not _UUID_RE.match(fix_id):
            continue
        category = classify(entry)
        if category == "denuvowo":
            continue
        out.append({
            "source": "luatools",
            "id": fix_id,
            "title": str(entry.get("title") or "").strip(),
            "description": str(entry.get("description") or "").strip(),
            "category": category,
            "tags": _tag_names(entry),
            "size": "",
            "createdAt": str(entry.get("createdAt") or ""),
            "_order": order,
        })
    return out


def _tag_list(entry: Dict) -> List[Dict]:
    out = []
    for tag in entry.get("tags") or []:
        if isinstance(tag, dict) and tag.get("id") and tag.get("name"):
            color = str(tag.get("color") or "")
            out.append({"id": str(tag["id"]), "name": str(tag["name"]),
                        "slug": str(tag.get("slug") or ""),
                        "color": color if re.fullmatch(r"#[0-9a-fA-F]{3,8}", color) else ""})
    return out


def _steam_image(url: Any) -> str:
    """Only Steam CDN artwork is shown; anything else is dropped."""
    if not isinstance(url, str):
        return ""
    match = re.match(r"^https://([a-z0-9.-]+)/", url)
    host = match.group(1) if match else ""
    return url if host.endswith((".steamstatic.com", ".akamaihd.net")) else ""


def parse_listings(payload: Any) -> Dict[str, List[Dict]]:
    """lua.tools /api/denuvo/listings -> {"games": [...], "tags": [...]} (pure)."""
    games, tags = [], []
    if not isinstance(payload, dict):
        return {"games": games, "tags": tags}
    for entry in payload.get("games") or []:
        if not isinstance(entry, dict):
            continue
        appid = str(entry.get("appid") or "")
        if not appid.isdigit() or int(appid) <= 0:
            continue
        games.append({
            "appid": int(appid),
            "name": str(entry.get("name") or "").strip() or appid,
            "image": _steam_image(entry.get("header_image")),
            "fixCount": int(entry.get("fixCount") or 0) if str(entry.get("fixCount") or "0").isdigit() else 0,
            "tags": [tag["id"] for tag in _tag_list(entry)],
        })
    tags = _tag_list({"tags": payload.get("tags")})
    return {"games": games, "tags": tags}


def parse_game_fixes(payload: Any) -> List[Dict]:
    """Every lua.tools fix of one game, with its manifest/fix slots (pure).

    Unlike parse_lua_tools this keeps manifest-only and DenuvOwO entries, so
    the catalogue screen shows what lua.tools shows; "applicable" says whether
    the fix slot can be applied on Linux.
    """
    out = []
    if not isinstance(payload, dict):
        return out
    for entry in payload.get("fixes") or []:
        if not isinstance(entry, dict):
            continue
        fix_id = str(entry.get("id") or "").lower()
        if not _UUID_RE.match(fix_id):
            continue
        has_fix = entry.get("hasFix") is True
        has_manifest = entry.get("hasManifest") is True
        if not (has_fix or has_manifest):
            continue
        category = classify(entry)
        out.append({
            "source": "luatools",
            "id": fix_id,
            "title": str(entry.get("title") or "").strip(),
            "description": str(entry.get("description") or "").strip(),
            "category": category,
            "tags": _tag_list(entry),
            "hasFix": has_fix,
            "hasManifest": has_manifest,
            "applicable": has_fix and category != "denuvowo",
            "createdAt": str(entry.get("createdAt") or ""),
        })
    return out


def ryuu_fixes_for_app(catalog: Any, appid: int) -> List[Dict]:
    """Usable Ryuu fixes for one app from the fixes.json catalogue."""
    out = []
    if not isinstance(catalog, list):
        return out
    for game in catalog:
        if not isinstance(game, dict) or str(game.get("appid")) != str(appid):
            continue
        for order, entry in enumerate(game.get("fixes") or []):
            if not isinstance(entry, dict):
                continue
            filename = str(entry.get("filename") or "")
            if not ryuu_download_url(entry):
                continue
            category = classify(entry)
            if category == "denuvowo":
                continue
            out.append({
                "source": "ryuu",
                "id": filename,
                "title": filename.rsplit(".", 1)[0],
                "description": "",
                "category": category,
                "tags": _tag_names(entry),
                "size": str(entry.get("size") or ""),
                "createdAt": "",
                "_order": order,
            })
    return out


def ryuu_download_url(entry: Dict) -> str:
    """The fix's URL on generator.ryuu.lol, or "" if it points anywhere else."""
    filename = str(entry.get("filename") or "")
    if not filename or "/" in filename or "\\" in filename or filename in (".", ".."):
        return ""
    href = str(entry.get("href") or "")
    expected = RYUU_FIX_PREFIX + filename
    if href and href not in (expected, RYUU_FIX_PREFIX + quote(filename)):
        return ""
    return RYUU_FIX_PREFIX + quote(filename)


def find_ryuu_entry(catalog: Any, appid: int, filename: str) -> Optional[Dict]:
    if not isinstance(catalog, list):
        return None
    for game in catalog:
        if isinstance(game, dict) and str(game.get("appid")) == str(appid):
            for entry in game.get("fixes") or []:
                if isinstance(entry, dict) and str(entry.get("filename") or "") == filename:
                    return entry
    return None


def rank_fixes(fixes: List[Dict]) -> List[Dict]:
    """Best first: category, then lua.tools before Ryuu, then newest, then source order."""
    ordered = sorted(fixes, key=lambda f: f.get("_order", 0))
    ordered.sort(key=lambda f: f.get("createdAt") or "", reverse=True)
    ordered.sort(key=lambda f: (CATEGORY_RANK.get(f["category"], 99),
                                0 if f["source"] == "luatools" else 1))
    return [{k: v for k, v in fix.items() if k != "_order"} for fix in ordered]


# ---------------------------------------------------------------------------
# I/O
# ---------------------------------------------------------------------------

def _read_ryuu_cache() -> Dict:
    try:
        with open(data_path(RYUU_CACHE_FILE), "r", encoding="utf-8") as handle:
            cached = json.load(handle)
        if isinstance(cached, dict) and isinstance(cached.get("catalog"), list):
            return cached
    except Exception:
        pass
    return {}


def _write_ryuu_cache(catalog: list) -> None:
    path = data_path(RYUU_CACHE_FILE)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"at": time.time(), "catalog": catalog}, handle)
        os.replace(tmp, path)
    except Exception as exc:
        logger.warning(f"DeckTools: could not cache Ryuu fixes: {exc}")


async def load_ryuu_catalog() -> list:
    loop = asyncio.get_running_loop()
    cached = await loop.run_in_executor(None, _read_ryuu_cache)
    if cached and time.time() - float(cached.get("at") or 0) < RYUU_CACHE_TTL:
        return cached["catalog"]
    try:
        client = await ensure_http_client("Ryuu fixes")
        resp = await client.get(RYUU_CATALOG_URL, timeout=15)
        if resp.status_code == 200:
            catalog = resp.json()
            if isinstance(catalog, list):
                await loop.run_in_executor(None, _write_ryuu_cache, catalog)
                return catalog
        logger.warning(f"DeckTools: Ryuu fixes catalogue answered HTTP {resp.status_code}")
    except Exception as exc:
        logger.warning(f"DeckTools: Ryuu fixes catalogue unavailable: {exc}")
    return cached.get("catalog", []) if cached else []


async def lua_tools_fixes(appid: int) -> List[Dict]:
    try:
        client = await ensure_http_client("lua.tools fixes")
        resp = await client.get(f"{LUA_TOOLS_API}/api/denuvo/fixes?appid={int(appid)}", timeout=15)
        if resp.status_code != 200:
            return []
        return parse_lua_tools(resp.json())
    except Exception as exc:
        logger.warning(f"DeckTools: lua.tools fixes unavailable: {exc}")
        return []


LISTINGS_CACHE_FILE = "luatools_listings.json"
LISTINGS_CACHE_TTL = 30 * 60


async def lua_tools_listings(force: bool = False) -> Dict[str, Any]:
    """Every game with a lua.tools fix (public), cached for half an hour."""
    from utils import read_json, write_json
    loop = asyncio.get_running_loop()
    path = data_path(LISTINGS_CACHE_FILE)
    cached = await loop.run_in_executor(None, read_json, path)
    fresh = isinstance(cached.get("at"), (int, float)) and time.time() - cached["at"] < LISTINGS_CACHE_TTL
    if cached.get("games") and fresh and not force:
        return {"games": cached["games"], "tags": cached.get("tags", []), "origin": "cache"}
    try:
        client = await ensure_http_client("lua.tools listings")
        resp = await client.get(f"{LUA_TOOLS_API}/api/denuvo/listings", timeout=30)
        if resp.status_code == 200:
            parsed = await loop.run_in_executor(None, parse_listings, resp.json())
            if parsed["games"]:
                await loop.run_in_executor(None, write_json, path, {"at": time.time(), **parsed})
                return {**parsed, "origin": "network"}
        logger.warning(f"DeckTools: lua.tools listings answered HTTP {resp.status_code}")
    except Exception as exc:
        logger.warning(f"DeckTools: lua.tools listings unavailable: {exc}")
    if cached.get("games"):
        return {"games": cached["games"], "tags": cached.get("tags", []), "origin": "stale"}
    return {"games": [], "tags": [], "origin": "unavailable"}


async def lua_tools_game_fixes(appid: int) -> Optional[List[Dict]]:
    """All lua.tools fixes of a game for the catalogue screen, or None if unreachable."""
    try:
        client = await ensure_http_client("lua.tools fixes")
        resp = await client.get(f"{LUA_TOOLS_API}/api/denuvo/fixes?appid={int(appid)}", timeout=15)
        if resp.status_code == 404:
            return []
        if resp.status_code != 200:
            return None
        return parse_game_fixes(resp.json())
    except Exception as exc:
        logger.warning(f"DeckTools: lua.tools fixes unavailable: {exc}")
        return None


async def fixes_for_app(appid: int) -> List[Dict]:
    lua, catalog = await asyncio.gather(lua_tools_fixes(appid), load_ryuu_catalog())
    return rank_fixes(lua + ryuu_fixes_for_app(catalog, appid))


async def resolve_download(appid: int, source: str, fix_id: str, slot: str = "fix") -> Dict:
    """{"url", "headers"} for a catalogue fix, or {"errorCode"}.

    "authentication" means the user must (re)enter the source's login.
    slot "manifest" (lua.tools only) is the fix's own .lua/zip manifest.
    """
    if slot not in ("fix", "manifest") or (slot == "manifest" and source != "luatools"):
        return {"errorCode": "invalid_fix"}
    if source == "luatools":
        import lua_tools_auth
        fix_id = str(fix_id or "").lower()
        if not _UUID_RE.match(fix_id):
            return {"errorCode": "invalid_fix"}
        token, error = await lua_tools_auth.get_valid_access_token()
        if not token:
            return {"errorCode": "authentication" if error in ("not_signed_in", "session_expired")
                    else error or "download_unavailable"}
        client = await ensure_http_client("lua.tools download")
        try:
            resp = await client.get(
                f"{LUA_TOOLS_API}/api/denuvo/download?fix={quote(fix_id)}&slot={slot}",
                headers={"Authorization": f"Bearer {token}"}, timeout=30)
        except Exception:
            return {"errorCode": "download_unavailable"}
        if resp.status_code == 401:
            await lua_tools_auth.forget_session()
            return {"errorCode": "authentication"}
        if resp.status_code != 200:
            return {"errorCode": "download_unavailable"}
        try:
            url = resp.json().get("url")
        except Exception:
            url = None
        if not isinstance(url, str) or not url.startswith("https://") or re.search(r"[\r\n\s]", url):
            return {"errorCode": "invalid_response"}
        return {"url": url, "headers": {}}

    if source == "ryuu":
        from api_manifest import ryuu_headers
        entry = find_ryuu_entry(await load_ryuu_catalog(), appid, str(fix_id or ""))
        url = ryuu_download_url(entry) if entry else ""
        if not url:
            return {"errorCode": "invalid_fix"}
        headers = ryuu_headers()
        if not headers:
            return {"errorCode": "authentication"}
        return {"url": url, "headers": headers}

    return {"errorCode": "invalid_fix"}
