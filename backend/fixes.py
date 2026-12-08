"""Game fix lookup, application, and removal logic (async port)."""

from __future__ import annotations

import asyncio
import json
import os
import posixpath
import shutil
import subprocess
import tempfile
import re
import time
import zipfile
from urllib.parse import urlparse
from datetime import datetime
from typing import Any, Dict

from downloads import fetch_app_name
from http_client import ensure_http_client
from steam_utils import get_game_install_path_response, _parse_vdf_simple, detect_steam_install_path
from paths import data_path, find_steam_root, user_owner
from utils import ensure_temp_download_dir

try:
    import decky  # type: ignore
    logger = decky.logger
except ImportError:
    import logging
    logger = logging.getLogger("decktools")

FIX_DOWNLOAD_STATE: Dict[int, Dict[str, Any]] = {}
UNFIX_STATE: Dict[int, Dict[str, Any]] = {}


def _set_fix_download_state(appid: int, update: dict) -> None:
    state = FIX_DOWNLOAD_STATE.get(appid) or {}
    state.update(update)
    FIX_DOWNLOAD_STATE[appid] = state


def _get_fix_download_state(appid: int) -> dict:
    return FIX_DOWNLOAD_STATE.get(appid, {}).copy()


def _set_unfix_state(appid: int, update: dict) -> None:
    state = UNFIX_STATE.get(appid) or {}
    state.update(update)
    UNFIX_STATE[appid] = state


def _get_unfix_state(appid: int) -> dict:
    return UNFIX_STATE.get(appid, {}).copy()


FIXES_INDEX_URL = "https://index.luatools.work/fixes-index.json"
FIXES_INDEX_TTL = 6 * 3600
GENERIC_FIX_URL = "https://files.luatools.work/GameBypasses/{appid}.zip"
ONLINE_FIX_URL = "https://files.luatools.work/OnlineFix1/{appid}.zip"

# Hosts a fix archive may be downloaded from.  apply_game_fix takes the URL
# from the frontend, and the archive is unpacked into a game folder as root,
# so only the mirrors this backend itself resolves are accepted.
ALLOWED_FIX_HOSTS = {"files.luatools.work", "index.luatools.work", "api.perondepot.xyz"}


def _fix_url_allowed(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    return (parsed.scheme == "https" and not parsed.username and not parsed.password
            and (parsed.hostname or "").lower() in ALLOWED_FIX_HOSTS)


def _index_lists(data: Any) -> Dict[str, set]:
    """{"generic": {appid,...}, "online": {...}} from the index payload, or {} if malformed."""
    if not isinstance(data, dict):
        return {}
    out = {}
    for key, field in (("generic", "genericFixes"), ("online", "onlineFixes")):
        ids = set()
        for value in data.get(field) or []:
            try:
                ids.add(int(value))
            except (TypeError, ValueError):
                continue
        out[key] = ids
    return out if any(out.values()) else {}


def _read_index_cache() -> Dict[str, Any]:
    try:
        with open(data_path("fixes_index.json"), "r", encoding="utf-8") as handle:
            cached = json.load(handle)
        if isinstance(cached, dict) and isinstance(cached.get("data"), dict):
            return cached
    except Exception:
        pass
    return {}


def _write_index_cache(data: dict) -> None:
    path = data_path("fixes_index.json")
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"at": time.time(), "data": data}, handle)
        os.replace(tmp, path)
    except Exception as exc:
        logger.warning(f"DeckTools: could not cache fixes index: {exc}")


async def _load_fixes_index() -> Dict[str, set]:
    """The fixes index: fresh cache, else network, else a stale cache, else {}."""
    loop = asyncio.get_running_loop()
    cached = await loop.run_in_executor(None, _read_index_cache)
    if cached and time.time() - float(cached.get("at") or 0) < FIXES_INDEX_TTL:
        lists = _index_lists(cached["data"])
        if lists:
            return lists
    try:
        client = await ensure_http_client("FixesIndex")
        resp = await client.get(FIXES_INDEX_URL, timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            lists = _index_lists(data)
            if lists:
                await loop.run_in_executor(None, _write_index_cache, data)
                return lists
        logger.warning(f"DeckTools: fixes index answered HTTP {resp.status_code}")
    except Exception as exc:
        logger.warning(f"DeckTools: fixes index unavailable: {exc}")
    return _index_lists(cached.get("data")) if cached else {}


async def _probe_fix(client, url: str) -> int:
    """HTTP status of a legacy fix URL; 404 when the host redirects elsewhere.

    files.luatools.work answers every path with a redirect to its home page,
    which a redirect-following HEAD would report as 200 for every game.
    """
    try:
        resp = await client.head(url, follow_redirects=True, timeout=10)
    except Exception:
        return 0
    if resp.status_code == 200 and str(resp.url or url).split("?")[0] != url:
        return 404
    return resp.status_code


async def check_for_fixes(appid: int) -> dict:
    try:
        appid = int(appid)
    except Exception:
        return {"success": False, "error": "Invalid appid"}

    result: Dict[str, Any] = {
        "success": True,
        "appid": appid,
        "gameName": "",
        "genericFix": {"status": 0, "available": False},
        "onlineFix": {"status": 0, "available": False},
    }

    try:
        result["gameName"] = await fetch_app_name(appid) or f"Unknown Game ({appid})"
    except Exception:
        result["gameName"] = f"Unknown Game ({appid})"

    urls = {"generic": GENERIC_FIX_URL.format(appid=appid), "online": ONLINE_FIX_URL.format(appid=appid)}
    client = await ensure_http_client("CheckForFixes")
    index = await _load_fixes_index()
    if index:
        statuses = {kind: 200 if appid in index.get(kind, set()) else 404 for kind in urls}
    else:
        # No index at all (first run offline, or the index host is down):
        # fall back to asking the file host directly.
        generic, online = await asyncio.gather(_probe_fix(client, urls["generic"]),
                                               _probe_fix(client, urls["online"]))
        statuses = {"generic": generic, "online": online}

    for kind, key in (("generic", "genericFix"), ("online", "onlineFix")):
        result[key]["status"] = statuses[kind]
        result[key]["available"] = statuses[kind] == 200
        if statuses[kind] == 200:
            result[key]["url"] = urls[kind]

    from fix_catalog import fixes_for_app
    try:
        result["catalog"] = await fixes_for_app(appid)
    except Exception as exc:
        logger.warning(f"DeckTools: fix catalogue failed for {appid}: {exc}")
        result["catalog"] = []
    return result


_ONLINEFIX_CACHE = "onlinefix_index.json"


async def resolve_online_fix(appid: int, game_name: str = "") -> dict:
    """Online Fix from the perondepot mirror, found by the game's name (no login)."""
    import onlinefix
    from utils import read_json, write_json
    try:
        appid = int(appid)
    except Exception:
        return {"success": False, "error": "Invalid appid"}
    name = str(game_name or "").strip()
    if not name:
        try:
            name = await fetch_app_name(appid) or ""
        except Exception:
            name = ""
    if not name:
        return {"success": True, "found": False}

    client = await ensure_http_client("online-fix mirror")
    loop = asyncio.get_running_loop()
    cache_path = data_path(_ONLINEFIX_CACHE)
    cached = await loop.run_in_executor(None, read_json, cache_path)

    async def get(url: str, timeout: float):
        resp = await client.get(url, timeout=timeout)
        return resp.status_code, resp.text

    def write(body: str) -> None:
        try:
            write_json(cache_path, {"at": time.time(), "body": body})
        except Exception as exc:
            logger.warning(f"DeckTools: online-fix index cache not saved: {exc}")

    body, origin = await onlinefix.fetch_index(get, lambda: cached, write)
    if not body:
        return {"success": False, "error": "online_fix_index_unavailable"}
    entry = await loop.run_in_executor(None, onlinefix.find_fix, body, name)
    if not entry:
        return {"success": True, "found": False, "origin": origin}
    return {"success": True, "found": True, "url": onlinefix.fix_url(entry),
            "name": entry["name"], "origin": origin}


class FixAuthError(Exception):
    """The fix host refused the saved login."""


async def _download_and_extract_fix(appid: int, download_url: str, install_path: str, fix_type: str,
                                    game_name: str = "", headers: Dict[str, str] | None = None,
                                    source: str = "", fix_id: str = "") -> None:
    client = await ensure_http_client("fix download")
    dest_zip = ""
    try:
        dest_root = ensure_temp_download_dir()
        dest_zip = os.path.join(dest_root, f"fix_{appid}.zip")
        _set_fix_download_state(appid, {"status": "downloading", "bytesRead": 0, "totalBytes": 0,
                                        "error": None, "errorCode": None, "source": source})

        async with client.stream("GET", download_url, follow_redirects=True, timeout=30,
                                 headers=headers or {}) as resp:
            if resp.status_code in (401, 403):
                raise FixAuthError(f"HTTP {resp.status_code}")
            resp.raise_for_status()
            total = int(resp.headers.get("Content-Length", "0") or "0")
            _set_fix_download_state(appid, {"totalBytes": total})

            with open(dest_zip, "wb") as output:
                async for chunk in resp.aiter_bytes():
                    if not chunk:
                        continue
                    if _get_fix_download_state(appid).get("status") == "cancelled":
                        raise RuntimeError("cancelled")
                    output.write(chunk)
                    read = int(_get_fix_download_state(appid).get("bytesRead", 0)) + len(chunk)
                    _set_fix_download_state(appid, {"bytesRead": read})

        if not _archive_kind(dest_zip):
            raise ValueError("invalid_archive")
        _set_fix_download_state(appid, {"status": "extracting"})

        # Run extraction in executor (blocking I/O)
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, _extract_fix_sync, appid, dest_zip, install_path, fix_type, game_name,
                                   download_url, fix_id)

    except Exception as exc:
        if str(exc) == "cancelled":
            try:
                if dest_zip:
                    os.remove(dest_zip)
            except Exception:
                pass
            _set_fix_download_state(appid, {"status": "cancelled", "success": False, "error": "Cancelled by user"})
            return
        if isinstance(exc, FixAuthError):
            logger.warning(f"DeckTools: fix host refused the login ({source}): {exc}")
            if source == "ryuu" and "401" in str(exc):
                from api_manifest import clear_ryu_cookie
                clear_ryu_cookie()
            _set_fix_download_state(appid, {"status": "failed", "errorCode": "authentication",
                                            "error": str(exc)})
        elif str(exc) == "invalid_archive":
            _set_fix_download_state(appid, {"status": "failed", "errorCode": "invalid_archive",
                                            "error": "The download is not a fix archive"})
        else:
            logger.warning(f"DeckTools: Failed to apply fix: {exc}")
            _set_fix_download_state(appid, {"status": "failed", "error": str(exc)})
        try:
            if dest_zip and os.path.exists(dest_zip):
                os.remove(dest_zip)
        except Exception:
            pass


def _is_path_safe(base_dir: str, member_name: str) -> bool:
    """Check that a zip member path stays within base_dir (prevents Zip Slip)."""
    # Normalise the member name and reject absolute paths
    clean = posixpath.normpath(member_name)
    if clean.startswith("/") or clean.startswith("\\"):
        return False
    # Resolve the final destination and verify it's inside base_dir
    resolved = os.path.realpath(os.path.join(base_dir, clean))
    base_resolved = os.path.realpath(base_dir)
    return resolved.startswith(base_resolved + os.sep) or resolved == base_resolved


_NESTED_ARCHIVE_RE = re.compile(r"\.(rar|7z)$", re.IGNORECASE)
_SECONDARY_VOLUME_RE = re.compile(r"(\.part0*([2-9]|\d{2,})\.rar|\.r\d+|\.z\d+)$", re.IGNORECASE)
_MAX_NESTED_ENTRIES = 20000


def _find_extractor() -> str:
    """A system tool that opens .rar/.7z (7-Zip or libarchive's bsdtar), or ""."""
    for name in ("7zz", "7z", "7za", "bsdtar"):
        found = shutil.which(name) or next(
            (p for p in (f"/usr/bin/{name}", f"/usr/local/bin/{name}") if os.access(p, os.X_OK)), "")
        if found:
            return found
    return ""


def _run_extractor(tool: str, archive: str, dest: str) -> bool:
    if os.path.basename(tool) == "bsdtar":
        cmd = [tool, "-xf", archive, "-C", dest]
    else:
        cmd = [tool, "x", "-bd", "-y", f"-o{dest}", archive]
    try:
        return subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=600).returncode == 0
    except Exception:
        return False


def _unpack_with_tool(tool: str, archive: str, install_path: str, base: str, note, prepare=None) -> bool:
    """Unpack a .rar/.7z into install_path/base through a private staging folder.

    Links and special files are refused, and every path is checked to stay
    inside the game folder.
    """
    stage = tempfile.mkdtemp(prefix="decktools_fix_")
    try:
        if not _run_extractor(tool, archive, stage):
            logger.warning(f"DeckTools: could not unpack archive {os.path.basename(archive)}")
            return False
        entries = []
        unsafe = False
        for root, dirs, files in os.walk(stage):
            for name in dirs + files:
                full = os.path.join(root, name)
                if os.path.islink(full) or not (os.path.isdir(full) or os.path.isfile(full)):
                    unsafe = True
            for name in files:
                entries.append(os.path.relpath(os.path.join(root, name), stage).replace(os.sep, "/"))
        if unsafe or len(entries) > _MAX_NESTED_ENTRIES:
            logger.warning(f"DeckTools: archive {os.path.basename(archive)} refused (links or too many entries)")
            return False
        for entry in entries:
            target_rel = posixpath.join(base, entry) if base else entry
            if not _is_path_safe(install_path, target_rel):
                continue
            target = os.path.join(install_path, target_rel)
            existed = os.path.exists(target)
            if prepare:
                prepare(target_rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copyfile(os.path.join(stage, entry), target)
            note(target_rel, existed)
        return True
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _archive_kind(path: str) -> str:
    """zip | rar | 7z | "" from the file's magic bytes."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(8)
    except OSError:
        return ""
    if zipfile.is_zipfile(path):
        return "zip"
    if head.startswith(b"Rar!\x1a\x07"):
        return "rar"
    if head.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z"
    return ""


def _extract_nested_archives(install_path: str, extracted_files: list, note, prepare=None) -> None:
    """Unpack .rar/.7z the fix shipped inside its zip (the archive *is* the crack).

    Best effort: without an extractor the archive is left in place and logged.
    Contents go through a private staging folder; links and special files are
    refused, and every path is checked to stay inside the game folder.
    """
    nested = [rel for rel in extracted_files if _NESTED_ARCHIVE_RE.search(rel)]
    if not nested:
        return
    tool = _find_extractor()
    if not tool:
        logger.warning("DeckTools: fix ships a .rar/.7z but no 7z or bsdtar is installed; left as is")
        return
    for rel in nested:
        archive = os.path.join(install_path, rel)
        if _SECONDARY_VOLUME_RE.search(rel) or not os.path.isfile(archive):
            continue
        _unpack_with_tool(tool, archive, install_path, posixpath.dirname(rel), note, prepare)

    # The volumes are spent once their contents are out.
    for rel in [r for r in extracted_files if _NESTED_ARCHIVE_RE.search(r) or _SECONDARY_VOLUME_RE.search(r)]:
        try:
            os.remove(os.path.join(install_path, rel))
        except OSError:
            pass
        extracted_files.remove(rel)


def fix_record_key(fix_type: str, source: str = "", fix_id: str = "") -> str:
    """Revert-record key: a lua.tools fix keeps its bare id, as the original
    LuaTools names it; anything else is keyed by source or by fix type."""
    if fix_id:
        return fix_id if source in ("", "luatools") else f"{source}-{fix_id}"
    return re.sub(r"[^a-z0-9]+", "-", (fix_type or "fix").lower()).strip("-") or "fix"


def _extract_fix_sync(appid: int, dest_zip: str, install_path: str, fix_type: str, game_name: str,
                      download_url: str, fix_id: str = "") -> None:
    """Synchronous extraction of fix zip (runs in executor).

    Every file the fix overwrites is backed up first (fix_backup), so
    removing the fix puts the game's own files back.
    """
    from proton import is_launcher
    from fix_backup import Recorder

    extracted_files = []
    new_launchers = []
    recorder = Recorder(install_path, appid, fix_id or fix_record_key(fix_type))

    def _note(rel_path: str, existed: bool) -> None:
        rel = rel_path.replace("\\", "/")
        extracted_files.append(rel)
        recorder.after(rel)
        if not existed and is_launcher(rel):
            new_launchers.append(rel)

    kind = _archive_kind(dest_zip)
    if kind in ("rar", "7z"):
        tool = _find_extractor()
        if not tool:
            _set_fix_download_state(appid, {"status": "failed", "errorCode": "no_extractor",
                                            "error": "7z or bsdtar is needed to open this fix"})
            return
        if not _unpack_with_tool(tool, dest_zip, install_path, "", _note, recorder.before):
            _set_fix_download_state(appid, {"status": "failed", "errorCode": "invalid_archive",
                                            "error": "The fix archive could not be unpacked"})
            return
    else:
        _extract_zip_members(appid, dest_zip, install_path, _note, recorder.before)
    _write_fix_record(appid, dest_zip, install_path, fix_type, game_name, download_url,
                      extracted_files, new_launchers, recorder)


def _extract_zip_members(appid: int, dest_zip: str, install_path: str, _note, prepare=None) -> None:
    with zipfile.ZipFile(dest_zip, "r") as archive:
        all_names = archive.namelist()
        appid_folder = f"{appid}/"

        top_level = set()
        for name in all_names:
            parts = name.split("/")
            if parts[0]:
                top_level.add(parts[0])

        if len(top_level) == 1 and appid_folder.rstrip("/") in top_level:
            for member in archive.namelist():
                if member.startswith(appid_folder) and member != appid_folder:
                    target_path = member[len(appid_folder):]
                    if not target_path:
                        continue
                    if not _is_path_safe(install_path, target_path):
                        logger.warning(f"Zip Slip blocked: {member}")
                        continue
                    source = archive.open(member)
                    target = os.path.join(install_path, target_path)
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    if not member.endswith("/"):
                        existed = os.path.exists(target)
                        if prepare:
                            prepare(target_path)
                        with open(target, "wb") as output:
                            output.write(source.read())
                        _note(target_path, existed)
                    source.close()
        else:
            for member in archive.namelist():
                if member.endswith("/"):
                    continue
                if not _is_path_safe(install_path, member):
                    logger.warning(f"Zip Slip blocked: {member}")
                    continue
                existed = os.path.exists(os.path.join(install_path, member))
                if prepare:
                    prepare(member)
                archive.extract(member, install_path)
                _note(member, existed)


def _write_fix_record(appid: int, dest_zip: str, install_path: str, fix_type: str, game_name: str,
                      download_url: str, extracted_files: list, new_launchers: list,
                      recorder=None) -> None:
    from proton import is_launcher

    def _note(rel_path: str, existed: bool) -> None:
        rel = rel_path.replace("\\", "/")
        extracted_files.append(rel)
        if recorder:
            recorder.after(rel)
        if not existed and is_launcher(rel):
            new_launchers.append(rel)

    _extract_nested_archives(install_path, extracted_files, _note, recorder.before if recorder else None)

    # Handle unsteam.ini placeholder replacement
    if fix_type.lower() == "online fix (unsteam)":
        for rel_path in extracted_files:
            if rel_path.lower().endswith("unsteam.ini"):
                ini_path = os.path.join(install_path, rel_path.replace("/", os.sep))
                if os.path.exists(ini_path):
                    try:
                        with open(ini_path, "r", encoding="utf-8", errors="ignore") as f:
                            contents = f.read()
                        updated = contents.replace("<appid>", str(appid))
                        if updated != contents:
                            with open(ini_path, "w", encoding="utf-8") as f:
                                f.write(updated)
                            if recorder:
                                recorder.after(rel_path)
                    except Exception:
                        pass
                break

    record_key = recorder.key if recorder and recorder.save() else ""

    # Write fix log
    log_file_path = os.path.join(install_path, f"luatools-fix-log-{appid}.log")
    try:
        existing = ""
        if os.path.exists(log_file_path):
            with open(log_file_path, "r", encoding="utf-8") as f:
                existing = f.read()
        with open(log_file_path, "w", encoding="utf-8") as f:
            if existing:
                f.write(existing)
                if not existing.endswith("\n"):
                    f.write("\n")
                f.write("\n---\n\n")
            f.write("[FIX]\n")
            f.write(f'Date: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}\n')
            f.write(f'Game: {game_name or f"Unknown Game ({appid})"}\n')
            f.write(f"Fix Type: {fix_type}\n")
            # Presigned links carry a signature in the query: keep only the path.
            f.write(f"Download URL: {download_url.split('?')[0]}\n")
            if record_key:
                f.write(f"Record: {record_key}\n")
            for launcher in new_launchers:
                f.write(f"Launcher: {launcher}\n")
            f.write("Files:\n")
            for fp in extracted_files:
                f.write(f"{fp}\n")
            f.write("[/FIX]\n")
    except Exception:
        pass

    _set_fix_download_state(appid, {"status": "done", "success": True})

    try:
        os.remove(dest_zip)
    except Exception:
        pass


async def apply_game_fix(appid: int, download_url: str, install_path: str, fix_type: str = "", game_name: str = "") -> dict:
    try:
        appid = int(appid)
    except Exception:
        return {"success": False, "error": "Invalid appid"}

    if not download_url or not install_path:
        return {"success": False, "error": "Missing download URL or install path"}
    if not _fix_url_allowed(download_url):
        return {"success": False, "error": "This fix download source is not allowed"}
    if not os.path.exists(install_path):
        return {"success": False, "error": "Install path does not exist"}

    _set_fix_download_state(appid, {"status": "queued", "bytesRead": 0, "totalBytes": 0, "error": None})
    asyncio.create_task(_download_and_extract_fix(appid, download_url, install_path, fix_type, game_name))
    return {"success": True}


async def apply_catalog_fix(appid: int, source: str, fix_id: str, fix_type: str = "", game_name: str = "") -> dict:
    """Apply a lua.tools / Ryuu fix.  URL and destination are resolved here, never taken from the UI."""
    try:
        appid = int(appid)
    except Exception:
        return {"success": False, "error": "Invalid appid"}

    install = get_game_install_path_response(appid)
    install_path = install.get("installPath") if install.get("success") else ""
    if not install_path or not os.path.isdir(install_path):
        return {"success": False, "errorCode": "not_installed", "error": "Game is not installed"}

    from fix_catalog import resolve_download
    resolved = await resolve_download(appid, str(source or ""), str(fix_id or ""))
    if resolved.get("errorCode"):
        return {"success": False, "errorCode": resolved["errorCode"], "source": source}

    _set_fix_download_state(appid, {"status": "queued", "bytesRead": 0, "totalBytes": 0,
                                    "error": None, "errorCode": None, "source": source})
    label = fix_type or f"{source} fix"
    asyncio.create_task(_download_and_extract_fix(
        appid, resolved["url"], install_path, label, game_name,
        headers=resolved.get("headers") or {}, source=source,
        fix_id=fix_record_key(label, source, str(fix_id or ""))))
    return {"success": True}


def get_apply_fix_status(appid: int) -> dict:
    try:
        appid = int(appid)
    except Exception:
        return {"success": False, "error": "Invalid appid"}
    return {"success": True, "state": _get_fix_download_state(appid)}


def cancel_apply_fix(appid: int) -> dict:
    try:
        appid = int(appid)
    except Exception:
        return {"success": False, "error": "Invalid appid"}

    state = _get_fix_download_state(appid)
    if not state or state.get("status") in {"done", "failed"}:
        return {"success": True, "message": "Nothing to cancel"}

    _set_fix_download_state(appid, {"status": "cancelled", "success": False, "error": "Cancelled by user"})
    return {"success": True}


def _split_fix_log(text: str) -> list:
    """``[{"date", "record", "files", "raw"}]`` per [FIX] block; one dateless block for old logs."""
    blocks = []
    if "[FIX]" not in text:
        files, in_files = [], False
        for line in text.split("\n"):
            line = line.strip()
            if line == "Files:":
                in_files = True
            elif in_files and line:
                files.append(line)
        return [{"date": "", "record": "", "files": files, "raw": ""}]
    for chunk in text.split("[FIX]"):
        if not chunk.strip():
            continue
        block = {"date": "", "record": "", "files": [], "raw": []}
        in_files = False
        for line in chunk.split("\n"):
            stripped = line.strip()
            if stripped in ("[/FIX]", "---"):
                break
            block["raw"].append(line)
            if stripped.startswith("Date:"):
                block["date"] = stripped[len("Date:"):].strip()
            elif stripped.startswith("Record:"):
                block["record"] = stripped[len("Record:"):].strip()
            elif stripped == "Files:":
                in_files = True
            elif in_files and stripped:
                block["files"].append(stripped)
        block["raw"] = "[FIX]\n" + "\n".join(block["raw"]).strip("\n") + "\n[/FIX]"
        blocks.append(block)
    return blocks


def _unfix_game_worker(appid: int, install_path: str, fix_date: str = "") -> None:
    """Synchronous un-fix worker (runs in executor).

    A fix with a revert record gets the game's own files back (fix_backup);
    one from an older log, without a record, just has its files deleted.
    A revert that hits a file changed since, or a locked one, keeps its log
    entry and backups so it can be retried.
    """
    from fix_backup import read_record, revert

    try:
        log_file_path = os.path.join(install_path, f"luatools-fix-log-{appid}.log")
        if not os.path.exists(log_file_path):
            _set_unfix_state(appid, {"status": "failed", "error": "No fix log found."})
            return

        _set_unfix_state(appid, {"status": "removing", "progress": "Reading log file..."})
        with open(log_file_path, "r", encoding="utf-8") as handle:
            blocks = _split_fix_log(handle.read())

        targets = [b for b in blocks if not fix_date or b["date"] == fix_date]
        keep = [b for b in blocks if b not in targets]
        # Newest first: a later fix may have overwritten an earlier one's files.
        targets.reverse()

        deleted = restored = conflicts = errors = 0
        conflict_file = ""
        for block in targets:
            if block["record"]:
                if read_record(install_path, block["record"]) is not None:
                    result = revert(install_path, block["record"])
                    restored += result["restored"]
                    deleted += result["deleted"]
                    if not result["ok"]:
                        conflicts += result["conflicts"]
                        errors += result["errors"]
                        conflict_file = conflict_file or result["conflictFile"]
                        keep.append(block)
                    continue
            for file_path in block["files"]:
                try:
                    if not _is_path_safe(install_path, file_path):
                        logger.warning(f"DeckTools: unfix skipped path outside the game: {file_path}")
                        continue
                    full_path = os.path.join(install_path, file_path)
                    if os.path.isfile(full_path):
                        os.remove(full_path)
                        deleted += 1
                except Exception:
                    pass

        remaining = [b["raw"] for b in blocks if b in keep and b["raw"]]
        try:
            if remaining:
                with open(log_file_path, "w", encoding="utf-8") as handle:
                    handle.write("\n\n---\n\n".join(remaining) + "\n")
            else:
                os.remove(log_file_path)
        except Exception:
            pass

        if conflicts or errors:
            _set_unfix_state(appid, {
                "status": "failed", "errorCode": "revert_conflict" if conflicts else "revert_partial",
                "conflictFile": conflict_file, "filesRemoved": deleted, "filesRestored": restored,
                "error": f"{conflicts} conflict(s), {errors} error(s)",
            })
            return
        _set_unfix_state(appid, {"status": "done", "success": True, "filesRemoved": deleted,
                                 "filesRestored": restored})
    except Exception as exc:
        _set_unfix_state(appid, {"status": "failed", "error": str(exc)})


async def unfix_game(appid: int, install_path: str = "", fix_date: str = "") -> dict:
    try:
        appid = int(appid)
    except Exception:
        return {"success": False, "error": "Invalid appid"}

    resolved_path = install_path
    if not resolved_path:
        result = get_game_install_path_response(appid)
        if not result.get("success") or not result.get("installPath"):
            return {"success": False, "error": "Could not find game install path"}
        resolved_path = result["installPath"]

    if not os.path.exists(resolved_path):
        return {"success": False, "error": "Install path does not exist"}

    UNFIX_STATE[appid] = {"status": "queued", "progress": "", "error": None}
    loop = asyncio.get_event_loop()
    loop.run_in_executor(None, _unfix_game_worker, appid, resolved_path, fix_date or "")
    return {"success": True}


def get_unfix_status(appid: int) -> dict:
    try:
        appid = int(appid)
    except Exception:
        return {"success": False, "error": "Invalid appid"}
    return {"success": True, "state": _get_unfix_state(appid)}


def get_installed_fixes() -> dict:
    """Scan all Steam library folders for games with fix logs."""
    try:
        steam_path = detect_steam_install_path()
        if not steam_path:
            return {"success": False, "error": "Steam not found"}

        library_vdf_path = os.path.join(steam_path, "config", "libraryfolders.vdf")
        if not os.path.exists(library_vdf_path):
            return {"success": False, "error": "libraryfolders.vdf not found"}

        with open(library_vdf_path, "r", encoding="utf-8") as handle:
            library_data = _parse_vdf_simple(handle.read())

        library_folders = library_data.get("libraryfolders", {})
        all_library_paths = []
        for folder_data in library_folders.values():
            if isinstance(folder_data, dict):
                folder_path = folder_data.get("path", "")
                if folder_path:
                    all_library_paths.append(folder_path.replace("\\\\", "\\"))

        installed_fixes = []
        for lib_path in all_library_paths:
            steamapps = os.path.join(lib_path, "steamapps")
            if not os.path.isdir(steamapps):
                continue
            try:
                for filename in os.listdir(steamapps):
                    if not filename.startswith("appmanifest_") or not filename.endswith(".acf"):
                        continue
                    try:
                        appid = int(filename.replace("appmanifest_", "").replace(".acf", ""))
                        acf_path = os.path.join(steamapps, filename)
                        with open(acf_path, "r", encoding="utf-8") as f:
                            manifest_data = _parse_vdf_simple(f.read())
                        app_state = manifest_data.get("AppState", {})
                        install_dir = app_state.get("installdir", "")
                        game_name = app_state.get("name", f"Unknown ({appid})")
                        if not install_dir:
                            continue
                        full_path = os.path.join(lib_path, "steamapps", "common", install_dir)
                        if not os.path.exists(full_path):
                            continue
                        log_path = os.path.join(full_path, f"luatools-fix-log-{appid}.log")
                        if not os.path.exists(log_path):
                            continue

                        with open(log_path, "r", encoding="utf-8") as lf:
                            log_content = lf.read()

                        if "[FIX]" in log_content:
                            for block in log_content.split("[FIX]"):
                                if not block.strip():
                                    continue
                                fix_data = {"appid": appid, "gameName": game_name, "installPath": full_path, "date": "", "fixType": "", "downloadUrl": "", "record": "", "filesCount": 0, "files": []}
                                in_files = False
                                files = []
                                for line in block.split("\n"):
                                    line = line.strip()
                                    if line == "[/FIX]":
                                        break
                                    if line.startswith("Date:"):
                                        fix_data["date"] = line.replace("Date:", "").strip()
                                    elif line.startswith("Fix Type:"):
                                        fix_data["fixType"] = line.replace("Fix Type:", "").strip()
                                    elif line.startswith("Download URL:"):
                                        fix_data["downloadUrl"] = line.replace("Download URL:", "").strip()
                                    elif line.startswith("Record:"):
                                        fix_data["record"] = line.replace("Record:", "").strip()
                                    elif line == "Files:":
                                        in_files = True
                                    elif in_files and line:
                                        files.append(line)
                                fix_data["filesCount"] = len(files)
                                fix_data["files"] = files
                                if fix_data["date"]:
                                    installed_fixes.append(fix_data)
                    except Exception:
                        continue
            except Exception:
                continue

        return {"success": True, "fixes": installed_fixes}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def apply_linux_native_fix(install_path: str) -> dict:
    """Fix permissions for Linux native games: chown to deck + chmod +rwx."""
    import stat
    import subprocess
    if os.name != "posix":
        return {"success": False, "error": "This fix is for Linux only."}
    if not install_path or not os.path.exists(install_path):
        return {"success": False, "error": "Game path not found."}
    try:
        # Fix ownership first (Decky runs as root, Steam runs as deck)
        try:
            subprocess.run(
                ["chown", "-R", user_owner(), install_path],
                timeout=120, capture_output=True,
            )
        except Exception as chown_exc:
            logger.warning(f"DeckTools: chown failed for {install_path}: {chown_exc}")

        count = 0
        for root, dirs, files in os.walk(install_path):
            # Directories: rwxr-xr-x (755) for traversal
            for d in dirs:
                dp = os.path.join(root, d)
                try:
                    os.chmod(dp, 0o755)
                except Exception:
                    pass
            # Files: rwxr-xr-x (755) — read+execute for all
            for name in files:
                fp = os.path.join(root, name)
                try:
                    os.chmod(fp, stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
                    count += 1
                except Exception:
                    pass
        return {"success": True, "count": count}
    except Exception as e:
        return {"success": False, "error": str(e)}


# ---------------------------------------------------------------------------
# Proton awareness: launch options for an applied fix, ProtonDB tier
# ---------------------------------------------------------------------------

_PLATFORM_CACHE: Dict[int, Any] = {}
_PROTONDB_CACHE: Dict[int, str] = {}
PROTONDB_TIERS = {"platinum", "gold", "silver", "bronze", "borked", "pending", "native"}


async def _has_linux_build(appid: int):
    """True/False from SteamCMD's common.oslist; None when unknown."""
    if appid in _PLATFORM_CACHE:
        return _PLATFORM_CACHE[appid]
    result = None
    try:
        client = await ensure_http_client("platforms")
        resp = await client.get(f"https://api.steamcmd.net/v1/info/{appid}", timeout=10)
        if resp.status_code == 200:
            oslist = (resp.json().get("data", {}).get(str(appid), {})
                      .get("common", {}).get("oslist"))
            if isinstance(oslist, str):
                result = "linux" in [p.strip().lower() for p in oslist.split(",")]
    except Exception as exc:
        logger.warning(f"DeckTools: platform lookup failed for {appid}: {exc}")
    if result is not None:
        _PLATFORM_CACHE[appid] = result
    return result


async def get_proton_status(appid: int) -> dict:
    """Whether a Windows fix can load: the game must run through Proton.

    A game with a native Linux build only does when the user forces a Proton
    tool in Properties → Compatibility.  A Windows-only game always does.
    """
    try:
        appid = int(appid)
    except Exception:
        return {"success": False, "error": "Invalid appid"}
    import proton
    steam_root = find_steam_root() or ""
    loop = asyncio.get_running_loop()
    tool = await loop.run_in_executor(None, proton.forced_tool, steam_root, appid)
    forced = proton.is_proton_name(tool)
    linux = await _has_linux_build(appid)
    return {
        "success": True,
        "forcedTool": tool or "",
        "protonForced": forced,
        "hasLinuxBuild": linux,
        # Unknown platform: assume Proton unless the game is known native.
        "runsOnProton": forced or linux is not True,
        "needsForcedProton": linux is True and not forced,
    }


def _fix_payload(appid: int):
    install = get_game_install_path_response(appid)
    install_path = install.get("installPath") if install.get("success") else ""
    if not install_path:
        return "", {"files": [], "launchers": []}
    from fix_log import applied_payload
    try:
        with open(os.path.join(install_path, f"luatools-fix-log-{appid}.log"), "r",
                  encoding="utf-8", errors="replace") as handle:
            return install_path, applied_payload(handle.read())
    except OSError:
        return install_path, {"files": [], "launchers": []}


async def get_fix_launch_options(appid: int) -> dict:
    """Launch options that make the applied fix load under Proton.

    The backend only computes the string; the frontend writes it with
    SteamClient.Apps.SetAppLaunchOptions, so localconfig.vdf is never edited
    behind Steam's back.  ``apply`` is false for a game that runs natively.
    """
    try:
        appid = int(appid)
    except Exception:
        return {"success": False, "error": "Invalid appid"}
    import proton
    status = await get_proton_status(appid)
    loop = asyncio.get_running_loop()
    install_path, payload = await loop.run_in_executor(None, _fix_payload, appid)
    if not install_path:
        return {"success": False, "error": "Game is not installed"}
    current = await loop.run_in_executor(None, proton.read_launch_options, find_steam_root() or "", appid)
    wanted = proton.fix_launch_options(current, payload["files"], payload["launchers"])
    return {
        "success": True,
        "current": current,
        "launchOptions": wanted,
        "changed": wanted != current,
        "apply": bool(status.get("runsOnProton")) and wanted != current,
        "launcher": proton.pick_launcher(payload["launchers"]) or "",
        "overrides": proton.build_dll_overrides(payload["files"]),
        "proton": status,
    }


async def get_clear_fix_launch_options(appid: int) -> dict:
    """The launch options with everything a fix added taken back out."""
    try:
        appid = int(appid)
    except Exception:
        return {"success": False, "error": "Invalid appid"}
    import proton
    loop = asyncio.get_running_loop()
    current = await loop.run_in_executor(None, proton.read_launch_options, find_steam_root() or "", appid)
    cleaned = proton.clear_fix_launch_options(current)
    return {"success": True, "current": current, "launchOptions": cleaned, "changed": cleaned != current}


async def get_protondb_status(appid: int) -> dict:
    """ProtonDB tier for the game ("" when it has no reports)."""
    try:
        appid = int(appid)
    except Exception:
        return {"success": False, "error": "Invalid appid"}
    if appid in _PROTONDB_CACHE:
        return {"success": True, "tier": _PROTONDB_CACHE[appid]}
    try:
        client = await ensure_http_client("ProtonDB")
        resp = await client.get(
            f"https://www.protondb.com/api/v1/reports/summaries/{appid}.json", timeout=10)
    except Exception as exc:
        return {"success": False, "error": str(exc)}
    if resp.status_code == 404:
        _PROTONDB_CACHE[appid] = ""
        return {"success": True, "tier": ""}
    if resp.status_code != 200:
        return {"success": False, "error": f"HTTP {resp.status_code}"}
    try:
        tier = str(resp.json().get("tier") or "").lower()
    except Exception:
        tier = ""
    tier = tier if tier in PROTONDB_TIERS else ""
    _PROTONDB_CACHE[appid] = tier
    return {"success": True, "tier": tier}
