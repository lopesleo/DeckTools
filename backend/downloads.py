"""Handling of game manifest download flows and related utilities (async port).

All public functions return native Python types (dict/list/str/bool).
Decky Loader auto-serializes return values to JSON.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from typing import Any, Dict

from api_manifest import load_api_manifest, load_ryu_cookie, ryuu_headers
from download_progress import error_code
from config import (
    APPID_LOG_FILE,
    LOADED_APPS_FILE,
    USER_AGENT,
    APPLIST_URL,
    APPLIST_FILE_NAME,
    APPLIST_DOWNLOAD_TIMEOUT,
    GAMES_DB_FILE_NAME,
    GAMES_DB_URL,
)
from http_client import ensure_http_client
from paths import backend_path, data_path, get_plugin_dir, user_owner, user_path
from steam_utils import detect_steam_install_path, has_lua_for_app
from utils import ensure_temp_download_dir, read_text, write_text

try:
    import decky  # type: ignore
    logger = decky.logger
except ImportError:
    import logging
    logger = logging.getLogger("decktools")

DOWNLOAD_STATE: Dict[int, Dict[str, Any]] = {}
DOWNLOAD_TASKS: Dict[int, asyncio.Task] = {}

# Cache for app names
APP_NAME_CACHE: Dict[int, str] = {}

# Rate limiting for Steam API calls
_LAST_API_CALL_TIME = 0.0
_API_CALL_MIN_INTERVAL = 0.3  # 300ms between calls

# In-memory applist for fallback app name lookup
APPLIST_DATA: Dict[int, str] = {}
APPLIST_LOADED = False

# In-memory games database
GAMES_DB_DATA: Dict[str, Any] = {}
GAMES_DB_LOADED = False


_TERMINAL_STATUSES = {"done", "failed", "cancelled"}
_DOWNLOAD_LOG_KEEP = 20
_DOWNLOAD_LOG_BUFFER: Dict[int, list] = {}


def _dl_log(appid: int, message: str) -> None:
    """Add a line to this download's log (written to disk when it ends)."""
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    _DOWNLOAD_LOG_BUFFER.setdefault(appid, []).append(f"{stamp} {message}")


def _write_download_log(appid: int, lines: list) -> None:
    """Persist one download's log and keep only the newest ones."""
    from download_progress import logs_to_prune
    try:
        log_dir = data_path("logs")
        os.makedirs(log_dir, exist_ok=True)
        with open(os.path.join(log_dir, f"download_{appid}.log"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        names = sorted(os.listdir(log_dir),
                       key=lambda n: os.path.getmtime(os.path.join(log_dir, n)))
        for name in logs_to_prune(names, _DOWNLOAD_LOG_KEEP):
            os.remove(os.path.join(log_dir, name))
    except Exception as exc:
        logger.warning(f"DeckTools: could not write download log for {appid}: {exc}")


def _flush_download_log(appid: int) -> None:
    lines = _DOWNLOAD_LOG_BUFFER.pop(appid, None)
    if not lines:
        return
    try:
        asyncio.get_running_loop().run_in_executor(None, _write_download_log, appid, lines)
    except RuntimeError:
        _write_download_log(appid, lines)


def _set_download_state(appid: int, update: dict) -> None:
    state = DOWNLOAD_STATE.get(appid) or {}
    previous_status = state.get("status")
    state.update(update)
    DOWNLOAD_STATE[appid] = state

    status = update.get("status")
    if status and status != previous_status:
        if status == "queued":
            _DOWNLOAD_LOG_BUFFER.pop(appid, None)
        detail = f" — {update['error']}" if update.get("error") else ""
        _dl_log(appid, f"status: {status}{detail}")
        if status in _TERMINAL_STATUSES:
            _flush_download_log(appid)
    elif "sources" in update:
        for source in update["sources"]:
            _dl_log(appid, f"source {source.get('name')}: {source.get('status')} "
                           f"{source.get('bytes', 0)} bytes {source.get('error', '')}".rstrip())


def _get_download_state(appid: int) -> dict:
    return DOWNLOAD_STATE.get(appid, {}).copy()


def _is_download_cancelled(appid: int) -> bool:
    try:
        return _get_download_state(appid).get("status") == "cancelled"
    except Exception:
        return False


def _loaded_apps_path() -> str:
    return backend_path(LOADED_APPS_FILE)


def _appid_log_path() -> str:
    return backend_path(APPID_LOG_FILE)


# ---------------------------------------------------------------------------
# App name resolution
# ---------------------------------------------------------------------------

def _load_applist_into_memory() -> None:
    global APPLIST_DATA, APPLIST_LOADED
    if APPLIST_LOADED:
        return
    file_path = os.path.join(ensure_temp_download_dir(), APPLIST_FILE_NAME)
    if not os.path.exists(file_path):
        APPLIST_LOADED = True
        return
    try:
        with open(file_path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, list):
            for entry in data:
                if isinstance(entry, dict):
                    appid = entry.get("appid")
                    name = entry.get("name")
                    if appid and name and isinstance(name, str) and name.strip():
                        APPLIST_DATA[int(appid)] = name.strip()
        APPLIST_LOADED = True
    except Exception:
        APPLIST_LOADED = True


def _get_app_name_from_applist(appid: int) -> str:
    if not APPLIST_LOADED:
        _load_applist_into_memory()
    return APPLIST_DATA.get(int(appid), "")


def _get_loaded_app_name(appid: int) -> str:
    try:
        path = _loaded_apps_path()
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as handle:
                for line in handle.read().splitlines():
                    if line.startswith(f"{appid}:"):
                        name = line.split(":", 1)[1].strip()
                        if name:
                            return name
    except Exception:
        pass
    return _get_app_name_from_applist(appid)


def _preload_app_names_cache() -> None:
    # From appid log
    try:
        log_path = _appid_log_path()
        if os.path.exists(log_path):
            with open(log_path, "r", encoding="utf-8") as handle:
                for line in handle.read().splitlines():
                    if "]" in line and " - " in line:
                        try:
                            parts = line.split("]", 1)
                            if len(parts) < 2:
                                continue
                            content_parts = parts[1].strip().split(" - ", 2)
                            if len(content_parts) >= 2:
                                appid = int(content_parts[0].strip())
                                name = content_parts[1].strip()
                                if name and not name.startswith("Unknown"):
                                    APP_NAME_CACHE[appid] = name
                        except (ValueError, IndexError):
                            continue
    except Exception:
        pass
    # From loaded apps
    try:
        path = _loaded_apps_path()
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as handle:
                for line in handle.read().splitlines():
                    if ":" in line:
                        parts = line.split(":", 1)
                        try:
                            appid = int(parts[0].strip())
                            name = parts[1].strip()
                            if name:
                                APP_NAME_CACHE[appid] = name
                        except (ValueError, IndexError):
                            continue
    except Exception:
        pass
    try:
        _load_applist_into_memory()
    except Exception:
        pass


async def fetch_app_name(appid: int) -> str:
    """Fetch app name with caching and rate limiting."""
    global _LAST_API_CALL_TIME

    if appid in APP_NAME_CACHE and APP_NAME_CACHE[appid]:
        return APP_NAME_CACHE[appid]

    # Check applist
    applist_name = _get_app_name_from_applist(appid)
    if applist_name:
        APP_NAME_CACHE[appid] = applist_name
        return applist_name

    # Rate limit Steam API calls
    now = time.time()
    elapsed = now - _LAST_API_CALL_TIME
    if elapsed < _API_CALL_MIN_INTERVAL:
        await asyncio.sleep(_API_CALL_MIN_INTERVAL - elapsed)
    _LAST_API_CALL_TIME = time.time()

    # Steam API as fallback
    try:
        client = await ensure_http_client("fetch_app_name")
        url = f"https://store.steampowered.com/api/appdetails?appids={appid}"
        resp = await client.get(url, follow_redirects=True, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        entry = data.get(str(appid)) or {}
        if isinstance(entry, dict):
            inner = entry.get("data") or {}
            name = inner.get("name")
            if isinstance(name, str) and name.strip():
                APP_NAME_CACHE[appid] = name.strip()
                return name.strip()
    except Exception:
        pass

    APP_NAME_CACHE[appid] = ""
    return ""


def _get_installed_size_bytes(appid: int) -> int:
    """Return installed game size in bytes, or 0 if not found/installed."""
    try:
        from steam_utils import detect_steam_install_path, get_steam_libraries
        libraries = get_steam_libraries()
        steam_path = detect_steam_install_path() or user_path(".local/share/Steam")
        if not libraries:
            libraries = [{"path": steam_path}]

        for lib in libraries:
            lib_path = lib.get("path", "") if isinstance(lib, dict) else str(lib)
            acf = os.path.join(lib_path, "steamapps", f"appmanifest_{appid}.acf")
            if not os.path.exists(acf):
                continue
            # Try to find install dir from ACF
            import re as _re
            with open(acf, "r", encoding="utf-8") as f:
                content = f.read()
            m = _re.search(r'"installdir"\s+"([^"]+)"', content)
            if not m:
                continue
            game_dir = os.path.join(lib_path, "steamapps", "common", m.group(1))
            if not os.path.isdir(game_dir):
                continue
            # Fast size via du
            import subprocess
            result = subprocess.run(
                ["du", "-sb", game_dir],
                capture_output=True, text=True, timeout=15
            )
            if result.returncode == 0:
                return int(result.stdout.split()[0])
    except Exception:
        pass
    return 0


def _parse_storage_from_requirements(app_data: dict) -> int:
    """Parse required storage bytes from Steam's pc_requirements HTML.

    Steam returns strings like:
      '<strong>Storage:</strong> 10 GB available space'
    Returns bytes, or 0 if not found.
    """
    import re as _re
    for key in ("minimum", "recommended"):
        html = (app_data.get("pc_requirements") or {}).get(key) or ""
        if not html:
            continue
        # Strip tags then look for "Storage: N GB/MB"
        plain = _re.sub(r"<[^>]+>", "", html)
        m = _re.search(r"Storage[^:]*:\s*([\d.,]+)\s*(GB|MB|TB)", plain, _re.IGNORECASE)
        if m:
            value = float(m.group(1).replace(",", "."))
            unit = m.group(2).upper()
            if unit == "TB":
                return int(value * 1_000_000_000_000)
            if unit == "GB":
                return int(value * 1_073_741_824)
            if unit == "MB":
                return int(value * 1_048_576)
    return 0


async def get_game_notices(appid: int) -> dict:
    """Return game info, DRM and external launcher notices from the Steam store API."""
    try:
        client = await ensure_http_client("get_game_notices")
        url = f"https://store.steampowered.com/api/appdetails?appids={appid}&l=english"
        resp = await client.get(url, follow_redirects=True, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        app_data = (data.get(str(appid)) or {}).get("data") or {}
        if not app_data:
            return {"success": True, "notices": [], "info": None}

        # --- Game info ---
        name = app_data.get("name") or ""
        developers = app_data.get("developers") or []
        developer = developers[0] if developers else ""
        platforms = app_data.get("platforms") or {}
        metacritic = (app_data.get("metacritic") or {}).get("score")
        achievements_total = (app_data.get("achievements") or {}).get("total") or 0

        # Detect PT-BR support by stripping HTML tags from supported_languages
        import re as _re
        lang_raw = app_data.get("supported_languages") or ""
        lang_plain = _re.sub(r"<[^>]+>", "", lang_raw)
        has_ptbr = bool(_re.search(r"portuguese.*brazil|brazil.*portuguese", lang_plain, _re.IGNORECASE))

        # --- Game size ---
        size_bytes = _get_installed_size_bytes(appid)
        if not size_bytes:
            size_bytes = _parse_storage_from_requirements(app_data)

        info = {
            "name": name,
            "developer": developer,
            "metacritic": metacritic,
            "platforms": {
                "windows": bool(platforms.get("windows")),
                "linux": bool(platforms.get("linux")),
                "mac": bool(platforms.get("mac")),
            },
            "achievements": achievements_total,
            "hasPtBR": has_ptbr,
            "sizeBytes": size_bytes,
        }

        # --- DRM / launcher notices ---
        notices = []
        drm_text = app_data.get("drm_notice") or ""
        short_desc = app_data.get("short_description") or ""
        search_text = f"{drm_text} {short_desc}"

        if _re.search(r"denuvo", drm_text, _re.IGNORECASE):
            notices.append("denuvo")
        elif drm_text.strip():
            notices.append(f"drm:{drm_text.strip()[:120]}")

        launchers = [
            (r"ea app|ea desktop|electronic arts app", "EA App"),
            (r"ubisoft connect|uplay", "Ubisoft Connect"),
            (r"rockstar games launcher|social club", "Rockstar Games Launcher"),
            (r"battle\.?net", "Battle.net"),
            (r"epic games (store|launcher)", "Epic Games Launcher"),
            (r"xbox app|microsoft store", "Xbox App"),
            (r"2k launcher", "2K Launcher"),
            (r"bethesda\.?net", "Bethesda.net Launcher"),
        ]
        for pattern, label in launchers:
            if _re.search(pattern, search_text, _re.IGNORECASE):
                notices.append(f"launcher:{label}")

        return {"success": True, "notices": notices, "info": info}
    except Exception as e:
        return {"success": False, "notices": [], "info": None, "error": str(e)}


def _append_loaded_app(appid: int, name: str) -> None:
    try:
        path = _loaded_apps_path()
        lines = []
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as handle:
                lines = handle.read().splitlines()
        prefix = f"{appid}:"
        lines = [line for line in lines if not line.startswith(prefix)]
        lines.append(f"{appid}:{name}")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    except Exception as exc:
        logger.warning(f"DeckTools: _append_loaded_app failed for {appid}: {exc}")


def _remove_loaded_app(appid: int) -> None:
    try:
        path = _loaded_apps_path()
        if not os.path.exists(path):
            return
        with open(path, "r", encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        prefix = f"{appid}:"
        new_lines = [line for line in lines if not line.startswith(prefix)]
        if len(new_lines) != len(lines):
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("\n".join(new_lines) + ("\n" if new_lines else ""))
    except Exception:
        pass


def _log_appid_event(action: str, appid: int, name: str) -> None:
    try:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
        line = f"[{action}] {appid} - {name} - {stamp}\n"
        with open(_appid_log_path(), "a", encoding="utf-8") as handle:
            handle.write(line)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Applist & Games DB initialization
# ---------------------------------------------------------------------------

async def init_applist() -> None:
    file_path = os.path.join(ensure_temp_download_dir(), APPLIST_FILE_NAME)
    if not os.path.exists(file_path):
        try:
            client = await ensure_http_client("DownloadApplist")
            resp = await client.get(APPLIST_URL, follow_redirects=True, timeout=APPLIST_DOWNLOAD_TIMEOUT)
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, list):
                with open(file_path, "w", encoding="utf-8") as handle:
                    json.dump(data, handle)
        except Exception as exc:
            logger.warning(f"DeckTools: Failed to download applist: {exc}")
    _load_applist_into_memory()


async def init_games_db() -> None:
    global GAMES_DB_DATA, GAMES_DB_LOADED
    file_path = os.path.join(ensure_temp_download_dir(), GAMES_DB_FILE_NAME)
    try:
        client = await ensure_http_client("DownloadGamesDB")
        resp = await client.get(GAMES_DB_URL, follow_redirects=True, timeout=60)
        resp.raise_for_status()
        data = resp.json()
        with open(file_path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        GAMES_DB_DATA = data
        GAMES_DB_LOADED = True
    except Exception as exc:
        logger.warning(f"DeckTools: Failed to download Games DB: {exc}")
        if os.path.exists(file_path):
            try:
                with open(file_path, "r", encoding="utf-8") as handle:
                    GAMES_DB_DATA = json.load(handle)
                GAMES_DB_LOADED = True
            except Exception:
                pass


def get_games_database() -> dict:
    return {"success": True, "data": GAMES_DB_DATA, "loaded": GAMES_DB_LOADED}


# ---------------------------------------------------------------------------
# Process & install
# ---------------------------------------------------------------------------

def _zip_basename(name: str) -> str:
    """Get the basename of a zip entry, handling both / and \\ separators."""
    return name.replace("\\", "/").split("/")[-1]


async def _enrich_lua_with_linux_depot(appid: int, lua_text: str) -> tuple[str, bool]:
    """Add Linux depot to lua if the manifest is already in the local depotcache.

    Returns (lua_text, has_linux_depot). Only adds the depot if the manifest
    binary was already extracted from the zip — avoids 401 errors trying to
    fetch manifests anonymously from Steam CDN.
    """
    try:
        for m in re.finditer(r'addappid\(\s*(\d+)\s*,\s*\d+\s*,', lua_text):
            _ = m.group(1)  # windows depot present

        if not re.search(r'addappid\(\s*\d+\s*,\s*\d+\s*,', lua_text):
            return lua_text, False  # No depots to work with

        steam_path = detect_steam_install_path()
        depotcache_dir = os.path.join(steam_path or "", "depotcache")

        try:
            client = await ensure_http_client("EnrichLua")
            resp = await client.get(f"https://api.steamcmd.net/v1/info/{appid}", timeout=10)
            if resp.status_code != 200:
                return lua_text, False

            data = resp.json()
            if data.get("status") != "success":
                return lua_text, False

            app_depots = data.get("data", {}).get(str(appid), {}).get("depots", {})

            linux_depot_id = None
            linux_manifest = None
            linux_size = None

            for depot_id, depot_info in app_depots.items():
                if not depot_id.isdigit():
                    continue
                config = depot_info.get("config", {})
                if config.get("oslist") == "linux" and config.get("osarch") == "64":
                    linux_depot_id = depot_id
                    public = depot_info.get("manifests", {}).get("public", {})
                    if isinstance(public, dict):
                        linux_manifest = public.get("gid")
                        linux_size = public.get("size", 0)
                    break

            if not linux_depot_id or not linux_manifest:
                return lua_text, False

            # Only add the Linux depot if the manifest binary is already in depotcache
            # (placed there when the API zip contained it). Without it, DDM gets 401.
            manifest_file = os.path.join(depotcache_dir, f"{linux_depot_id}_{linux_manifest}.manifest")
            if not os.path.exists(manifest_file):
                logger.info(
                    f"DeckTools: Linux depot {linux_depot_id} found for {appid} "
                    f"but manifest {linux_manifest} not in depotcache — skipping enrichment"
                )
                return lua_text, False

            windows_token = None
            for m in re.finditer(r'addappid\(\s*(\d+)\s*,\s*\d+\s*,\s*"([^"]+)"', lua_text):
                windows_token = m.group(2)
                if windows_token:
                    break

            if not windows_token:
                return lua_text, False

            linux_line = f'addappid({linux_depot_id},1,"{windows_token}")\n'
            linux_manifest_line = f'--setManifestid({linux_depot_id},"{linux_manifest}",{linux_size})\n'
            lua_text = lua_text.rstrip() + "\n" + linux_line + linux_manifest_line
            logger.info(f"DeckTools: Added Linux depot {linux_depot_id} (manifest in depotcache) for {appid}")
            return lua_text, True

        except Exception as exc:
            logger.warning(f"DeckTools: Failed to enrich lua with Linux depot: {exc}")
            return lua_text, False

    except Exception as exc:
        logger.warning(f"DeckTools: Error in _enrich_lua_with_linux_depot: {exc}")
        return lua_text, False


async def _process_and_install_lua(appid: int, zip_path: str, keep_pins: bool = False) -> None:
    """Process downloaded zip: extract manifests and lua files."""
    import zipfile

    if _is_download_cancelled(appid):
        raise RuntimeError("cancelled")

    base_path = detect_steam_install_path()
    target_dir = os.path.join(base_path or "", "config", "stplug-in")
    os.makedirs(target_dir, exist_ok=True)

    # ACCELA/Bifrost launcher integration (skip AppImage - it's a GUI app)
    launcher_bin = _load_launcher_path()
    if os.path.exists(launcher_bin) and not launcher_bin.endswith(".AppImage"):
        logger.info(f"DeckTools: Sending {zip_path} to launcher at {launcher_bin}")
        try:
            if not os.access(launcher_bin, os.X_OK):
                os.chmod(launcher_bin, 0o755)
            clean_env = os.environ.copy()
            clean_env.pop("LD_LIBRARY_PATH", None)
            clean_env.pop("LD_PRELOAD", None)
            clean_env.pop("STEAM_RUNTIME", None)

            import subprocess
            proc = subprocess.Popen(
                [launcher_bin, zip_path],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=clean_env,
            )
            stdout, stderr = proc.communicate()
            if proc.returncode != 0:
                logger.warning(f"Launcher exited with code {proc.returncode}")
            if stderr:
                logger.warning(f"Launcher stderr: {stderr[:200]}")
        except Exception as e:
            logger.error(f"DeckTools: Failed to run launcher: {e}")

    # Extract manifests and lua from zip
    with zipfile.ZipFile(zip_path, "r") as archive:
        names = archive.namelist()
        logger.info(f"DeckTools: Zip contains {len(names)} entries: {names}")

        # Extract .manifest files to depotcache
        depotcache_dir = os.path.join(base_path or "", "depotcache")
        os.makedirs(depotcache_dir, exist_ok=True)
        for name in names:
            if _is_download_cancelled(appid):
                raise RuntimeError("cancelled")
            if name.lower().endswith(".manifest"):
                pure = _zip_basename(name)
                data = archive.read(name)
                out_path = os.path.join(depotcache_dir, pure)
                with open(out_path, "wb") as mf:
                    mf.write(data)
                logger.info(f"DeckTools: Extracted manifest -> {out_path}")

        # Find and process .lua file
        candidates = [n for n in names if re.fullmatch(r"\d+\.lua", _zip_basename(n))]

        if _is_download_cancelled(appid):
            raise RuntimeError("cancelled")

        chosen = None
        preferred = f"{appid}.lua"
        for name in candidates:
            if _zip_basename(name) == preferred:
                chosen = name
                break
        if chosen is None and candidates:
            chosen = candidates[0]
        if not chosen:
            raise RuntimeError("No numeric .lua file found in zip")

        data = archive.read(chosen)
        try:
            text = data.decode("utf-8")
        except Exception:
            text = data.decode("utf-8", errors="replace")

        # Comment out setManifestid() calls to prevent Steam from locking
        # manifest versions and showing an "Update" button (LuaToolsLinux approach).
        # A fix's manifest keeps them: the fix only works on that build, so an
        # update must not replace it (the original LuaTools' forceLocked).
        processed_lines = []
        for line in text.splitlines(True):
            if not keep_pins and re.match(r"^\s*setManifestid\(", line) and not re.match(r"^\s*--", line):
                line = re.sub(r"^(\s*)", r"\1--", line)
            processed_lines.append(line)
        processed_text = "".join(processed_lines)

        # Enrich lua with missing Linux depot if manifest is already in depotcache
        processed_text, has_linux_depot = await _enrich_lua_with_linux_depot(appid, processed_text)
        _set_download_state(appid, {"hasLinuxDepot": has_linux_depot})

        _set_download_state(appid, {"status": "installing"})
        dest_file = os.path.join(target_dir, f"{appid}.lua")
        if _is_download_cancelled(appid):
            raise RuntimeError("cancelled")
        with open(dest_file, "w", encoding="utf-8") as output:
            output.write(processed_text)
        logger.info(f"DeckTools: Installed lua -> {dest_file}")
        _set_download_state(appid, {"installedPath": dest_file})

    try:
        os.remove(zip_path)
    except Exception:
        pass


def _load_launcher_path() -> str:
    default_path = os.path.expanduser("~/.local/share/Bifrost/bin/Bifrost")
    # Also check the desktop user's home (Decky runs as root, so ~ is /root)
    deck_default = user_path(".local/share/Bifrost/bin/Bifrost")
    accela_appimage = user_path(".local/share/ACCELA/ACCELA.AppImage")
    try:
        path_file = data_path("launcher_path.txt")
        if os.path.exists(path_file):
            with open(path_file, "r", encoding="utf-8") as f:
                saved = f.read().strip()
                if saved:
                    return saved
    except Exception:
        pass
    if os.path.exists(deck_default):
        return deck_default
    if os.path.exists(accela_appimage):
        return accela_appimage
    return default_path


# ---------------------------------------------------------------------------
# Game install directory resolution
# ---------------------------------------------------------------------------

async def _fetch_installdir_from_api(appid: int) -> str:
    """Fetch the official installdir from Steam's store API (like ACCELA does)."""
    try:
        client = await ensure_http_client("steam_api")
        url = f"https://store.steampowered.com/api/appdetails?appids={appid}"
        resp = await client.get(url, timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            app_data = data.get(str(appid), {})
            if app_data.get("success"):
                install_dir = app_data.get("data", {}).get("install_dir")
                if install_dir:
                    logger.info(f"DeckTools: installdir from Steam API: {install_dir}")
                    return install_dir
    except Exception as e:
        logger.debug(f"DeckTools: Failed to fetch installdir from API: {e}")
    return ""


async def _determine_install_dir(appid: int, game_name: str, target_library_path: str = "") -> str:
    """Determine the directory to download game files into (like ACCELA).

    Priority: Steam API installdir > existing directory on disk > ACF > game name.
    If target_library_path is given, use that library instead of the primary one.
    """
    steam_path = detect_steam_install_path()
    if not steam_path:
        steam_path = user_path(".local/share/Steam")

    # Use target library if specified, otherwise default to primary Steam path
    library_base = target_library_path if target_library_path and os.path.isdir(target_library_path) else steam_path
    common_path = os.path.join(library_base, "steamapps", "common")

    # 1. Try Steam API for official installdir (like ACCELA's steam_api.py)
    api_installdir = await _fetch_installdir_from_api(appid)
    if api_installdir:
        full_path = os.path.join(common_path, api_installdir)
        logger.info(f"DeckTools: Install dir from Steam API: {full_path}")
        return full_path

    # 2. Check if a directory already exists on disk matching the game
    if os.path.isdir(common_path):
        # Check ACF installdir first
        acf_path = os.path.join(steam_path, "steamapps", f"appmanifest_{appid}.acf")
        if os.path.exists(acf_path):
            try:
                with open(acf_path, "r", encoding="utf-8") as f:
                    content = f.read()
                m = re.search(r'"installdir"\s+"([^"]+)"', content)
                if m:
                    acf_dir = m.group(1)
                    full_path = os.path.join(common_path, acf_dir)
                    if os.path.isdir(full_path):
                        logger.info(f"DeckTools: Install dir from ACF (verified on disk): {full_path}")
                        return full_path
                    # ACF dir doesn't exist — scan for similar directories
                    logger.info(f"DeckTools: ACF installdir '{acf_dir}' not found on disk, scanning...")
            except Exception:
                pass

        # Scan common/ for directories matching game name
        game_lower = game_name.lower()
        for d in os.listdir(common_path):
            if d.lower().startswith(game_lower[:20]) or game_lower.startswith(d.lower()[:20]):
                candidate = os.path.join(common_path, d)
                if os.path.isdir(candidate):
                    logger.info(f"DeckTools: Install dir matched on disk: {candidate}")
                    return candidate

    # 3. Fallback: use game name as directory name
    safe_name = re.sub(r'[<>:"/\\|?*]', '', game_name).strip()
    if not safe_name:
        safe_name = f"app_{appid}"
    full_path = os.path.join(common_path, safe_name)
    logger.info(f"DeckTools: Install dir from game name: {full_path}")
    return full_path


# ---------------------------------------------------------------------------
# DepotDownloader integration — download actual game files
# ---------------------------------------------------------------------------

# Persistent directory where DDM is cached after extraction
_DDM_CACHE_DIR = user_path(".local/share/DeckTools/deps")

# DepotDownloaderMod executable search paths (self-contained build)
_DDM_EXE_SEARCH_PATHS = [
    os.path.join(_DDM_CACHE_DIR, "DepotDownloaderMod"),
    user_path(".local/share/ACCELA/deps/DepotDownloaderMod"),
]

# DepotDownloaderMod DLL search paths (framework-dependent build)
_DDM_DLL_SEARCH_PATHS = [
    os.path.join(_DDM_CACHE_DIR, "DepotDownloaderMod.dll"),
    user_path(".local/share/ACCELA/deps/DepotDownloaderMod.dll"),
]

# Known locations where ACCELA AppImage may exist
_ACCELA_APPIMAGE_CANDIDATES = [
    user_path(".local/share/ACCELA/ACCELA.AppImage"),
    os.path.expanduser("~/.local/share/ACCELA/ACCELA.AppImage"),
]

# dotnet binary search paths
_DOTNET_SEARCH_PATHS = [
    user_path(".dotnet/dotnet"),
    user_path(".local/share/dotnet/dotnet"),
    os.path.expanduser("~/.dotnet/dotnet"),
    os.path.join(_DDM_CACHE_DIR, "dotnet", "dotnet"),
]


# ---------------------------------------------------------------------------
# DDM cache validation
# ---------------------------------------------------------------------------

_DDM_CACHE_MARKER = os.path.join(_DDM_CACHE_DIR, ".ddm_cache_info.json")


def _write_ddm_cache_marker(appimage_path: str) -> None:
    """Record AppImage identity alongside cached DDM for staleness detection."""
    try:
        st = os.stat(appimage_path)
        marker = {
            "appimage_path": appimage_path,
            "mtime": st.st_mtime,
            "size": st.st_size,
        }
        os.makedirs(_DDM_CACHE_DIR, exist_ok=True)
        with open(_DDM_CACHE_MARKER, "w", encoding="utf-8") as f:
            json.dump(marker, f)
    except Exception as exc:
        logger.warning(f"DeckTools: Failed to write DDM cache marker: {exc}")


def _is_ddm_cache_valid() -> bool:
    """Check if cached DDM matches the current ACCELA AppImage."""
    appimage = _find_accela_appimage()
    if not appimage:
        return True  # No AppImage to compare against

    ddm_exe = os.path.join(_DDM_CACHE_DIR, "DepotDownloaderMod")
    ddm_dll = os.path.join(_DDM_CACHE_DIR, "DepotDownloaderMod.dll")
    has_cache = os.path.exists(ddm_exe) or os.path.exists(ddm_dll)

    if not has_cache:
        return True  # Nothing cached to invalidate

    if not os.path.exists(_DDM_CACHE_MARKER):
        return False  # Cache exists but no marker — invalidate to be safe

    try:
        with open(_DDM_CACHE_MARKER, "r", encoding="utf-8") as f:
            marker = json.load(f)
        st = os.stat(appimage)
        return (marker.get("mtime") == st.st_mtime
                and marker.get("size") == st.st_size)
    except Exception:
        return False


def _invalidate_ddm_cache() -> None:
    """Remove all cached DDM files so they get re-extracted."""
    import shutil
    try:
        if os.path.isdir(_DDM_CACHE_DIR):
            shutil.rmtree(_DDM_CACHE_DIR, ignore_errors=True)
            logger.info("DeckTools: DDM cache invalidated (AppImage changed)")
    except Exception as exc:
        logger.warning(f"DeckTools: Failed to invalidate DDM cache: {exc}")


async def validate_ddm_cache() -> None:
    """Check DDM cache validity on startup; invalidate if stale."""
    loop = asyncio.get_event_loop()
    valid = await loop.run_in_executor(None, _is_ddm_cache_valid)
    if not valid:
        logger.info("DeckTools: ACCELA AppImage changed, invalidating DDM cache")
        await loop.run_in_executor(None, _invalidate_ddm_cache)


def _find_dotnet() -> str:
    """Find the dotnet runtime binary."""
    for path in _DOTNET_SEARCH_PATHS:
        if os.path.exists(path):
            return path
    # Try PATH
    import shutil
    found = shutil.which("dotnet")
    if found:
        return found
    return ""


def _find_accela_appimage() -> str:
    """Find the ACCELA AppImage file."""
    for path in _ACCELA_APPIMAGE_CANDIDATES:
        if os.path.isfile(path):
            return path
    # Scan ACCELA directories for any .AppImage file
    from paths import find_accela_root
    accela_root = find_accela_root()
    if accela_root:
        try:
            for f in os.listdir(accela_root):
                if f.lower().endswith(".appimage"):
                    return os.path.join(accela_root, f)
        except Exception:
            pass
    return ""


def _copy_ddm_from_tree(root_dir: str) -> str:
    """Search a directory tree for DDM files and copy them to the persistent cache.

    Returns the path to the cached DDM (exe or dll), or "" if not found.
    """
    import shutil

    ddm_found = ""
    ddm_dll_found = ""
    dotnet_found = ""
    for dirpath, _dirs, files in os.walk(root_dir):
        for fname in files:
            fl = fname.lower()
            if fname in ("DepotDownloaderMod", "DepotDownloader") and not fl.endswith(".dll"):
                ddm_found = os.path.join(dirpath, fname)
            elif fname in ("DepotDownloaderMod.dll", "DepotDownloader.dll"):
                ddm_dll_found = os.path.join(dirpath, fname)
            elif fname == "dotnet" and not fl.endswith((".dll", ".so")):
                dotnet_found = os.path.join(dirpath, fname)

    if not ddm_found and not ddm_dll_found:
        logger.warning("DeckTools: DepotDownloaderMod not found in tree")
        return ""

    os.makedirs(_DDM_CACHE_DIR, exist_ok=True)

    if ddm_found:
        dest = os.path.join(_DDM_CACHE_DIR, "DepotDownloaderMod")
        shutil.copy2(ddm_found, dest)
        os.chmod(dest, 0o755)
        logger.info(f"DeckTools: Cached DDM executable -> {dest}")
        return dest

    # Copy ALL files from DDM directory (runtimeconfig.json, deps, etc.)
    ddm_src_dir = os.path.dirname(ddm_dll_found)
    for item in os.listdir(ddm_src_dir):
        src = os.path.join(ddm_src_dir, item)
        dst = os.path.join(_DDM_CACHE_DIR, item)
        if os.path.isfile(src):
            shutil.copy2(src, dst)
        elif os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True)
    dest = os.path.join(_DDM_CACHE_DIR, "DepotDownloaderMod.dll")
    # If the original DLL was named DepotDownloader (without Mod), create aliases
    # so the rest of the codebase can always reference DepotDownloaderMod.*
    src_dll_name = os.path.basename(ddm_dll_found)
    if src_dll_name != "DepotDownloaderMod.dll":
        base_name = src_dll_name.replace(".dll", "")
        for ext in (".dll", ".runtimeconfig.json", ".deps.json"):
            src_f = os.path.join(_DDM_CACHE_DIR, base_name + ext)
            dst_f = os.path.join(_DDM_CACHE_DIR, "DepotDownloaderMod" + ext)
            if os.path.isfile(src_f) and not os.path.exists(dst_f):
                shutil.copy2(src_f, dst_f)

    # Copy dotnet if found and not available system-wide
    if dotnet_found and not _find_dotnet():
        dotnet_dest_dir = os.path.join(_DDM_CACHE_DIR, "dotnet")
        dotnet_src_dir = os.path.dirname(dotnet_found)
        if os.path.isdir(dotnet_src_dir):
            shutil.copytree(dotnet_src_dir, dotnet_dest_dir, dirs_exist_ok=True)
            os.chmod(os.path.join(dotnet_dest_dir, "dotnet"), 0o755)
            logger.info(f"DeckTools: Cached dotnet runtime -> {dotnet_dest_dir}")

    logger.info(f"DeckTools: Cached DDM directory ({len(os.listdir(ddm_src_dir))} files) -> {_DDM_CACHE_DIR}")
    return dest


def _extract_ddm_via_mount(appimage: str) -> str:
    """Fast path: FUSE-mount the AppImage and copy DDM without full extraction."""
    import signal
    import subprocess

    proc = None
    try:
        proc = subprocess.Popen(
            [appimage, "--appimage-mount"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        mount_point = proc.stdout.readline().decode("utf-8").strip()
        if not mount_point or not os.path.isdir(mount_point):
            logger.warning(f"DeckTools: AppImage mount returned invalid path: {mount_point!r}")
            return ""

        logger.info(f"DeckTools: AppImage FUSE-mounted at {mount_point}")
        return _copy_ddm_from_tree(mount_point)

    except Exception as exc:
        logger.warning(f"DeckTools: AppImage FUSE mount failed: {exc}")
        return ""
    finally:
        if proc and proc.poll() is None:
            try:
                proc.send_signal(signal.SIGTERM)
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


def _extract_ddm_via_full_extract(appimage: str) -> str:
    """Fallback: full --appimage-extract, copy DDM, then clean up."""
    import shutil
    import subprocess
    import tempfile

    extract_dir = os.path.join(tempfile.gettempdir(), "decktools_appimage_extract")
    try:
        if os.path.exists(extract_dir):
            shutil.rmtree(extract_dir, ignore_errors=True)
        os.makedirs(extract_dir, exist_ok=True)

        proc = subprocess.run(
            [appimage, "--appimage-extract"],
            cwd=extract_dir,
            capture_output=True, text=True, timeout=120,
        )
        if proc.returncode != 0:
            logger.warning(f"DeckTools: AppImage extraction failed: {proc.stderr[:200]}")
            return ""

        squashfs_root = os.path.join(extract_dir, "squashfs-root")
        if not os.path.isdir(squashfs_root):
            logger.warning("DeckTools: squashfs-root not found after extraction")
            return ""

        return _copy_ddm_from_tree(squashfs_root)

    except Exception as exc:
        logger.warning(f"DeckTools: AppImage full extraction failed: {exc}")
        return ""
    finally:
        try:
            if os.path.exists(extract_dir):
                shutil.rmtree(extract_dir, ignore_errors=True)
        except Exception:
            pass


def _extract_ddm_from_appimage() -> str:
    """Extract DepotDownloaderMod from ACCELA AppImage with caching.

    Tries fast FUSE mount first, falls back to full extraction.
    Writes a cache marker so staleness can be detected on next startup.
    """
    import stat as stat_mod

    appimage = _find_accela_appimage()
    if not appimage:
        return ""

    logger.info(f"DeckTools: Found ACCELA AppImage at {appimage}, extracting DDM...")

    try:
        st = os.stat(appimage)
        os.chmod(appimage, st.st_mode | stat_mod.S_IEXEC)
    except Exception:
        pass

    # Fast path: FUSE mount (no disk extraction)
    result = _extract_ddm_via_mount(appimage)
    if result:
        _write_ddm_cache_marker(appimage)
        return result

    # Fallback: full extraction
    logger.info("DeckTools: FUSE mount failed, falling back to --appimage-extract")
    result = _extract_ddm_via_full_extract(appimage)
    if result:
        _write_ddm_cache_marker(appimage)
    return result


def _find_ddm_executable() -> tuple[list[str], str]:
    """Find DepotDownloaderMod and return (cmd_prefix, description).

    Search order:
    1. Custom workshop tool path (user-configured)
    2. Known executable paths (DeckTools/deps, ACCELA/deps)
    3. Plugin backend directory
    4. DLL paths with dotnet runtime
    5. Auto-extract from ACCELA AppImage (last resort)

    Returns ([], "") if not found.
    """
    import stat as stat_mod
    from workshop import load_workshop_tool_path

    # 1. Check custom workshop tool path for executable
    custom = load_workshop_tool_path()
    if custom and os.path.exists(custom):
        if os.path.isdir(custom):
            exe = os.path.join(custom, "DepotDownloaderMod")
            if os.path.exists(exe):
                try:
                    st = os.stat(exe)
                    os.chmod(exe, st.st_mode | stat_mod.S_IEXEC)
                except Exception:
                    pass
                return [exe], f"executable: {exe}"
            dll = os.path.join(custom, "DepotDownloaderMod.dll")
            if os.path.exists(dll):
                dotnet = _find_dotnet()
                if dotnet:
                    return [dotnet, dll], f"dotnet+dll: {dll}"
        elif os.path.isfile(custom):
            if custom.endswith(".dll"):
                dotnet = _find_dotnet()
                if dotnet:
                    return [dotnet, custom], f"dotnet+dll: {custom}"
            else:
                try:
                    st = os.stat(custom)
                    os.chmod(custom, st.st_mode | stat_mod.S_IEXEC)
                except Exception:
                    pass
                return [custom], f"executable: {custom}"

    # 2. Check known executable paths (self-contained)
    for path in _DDM_EXE_SEARCH_PATHS:
        if os.path.exists(path):
            try:
                st = os.stat(path)
                os.chmod(path, st.st_mode | stat_mod.S_IEXEC)
            except Exception:
                pass
            return [path], f"executable: {path}"

    # 3. Plugin backend dir executable
    base = os.path.join(get_plugin_dir(), "backend")
    bundled_exe = os.path.join(base, "DepotDownloaderMod")
    if os.path.exists(bundled_exe):
        try:
            st = os.stat(bundled_exe)
            os.chmod(bundled_exe, st.st_mode | stat_mod.S_IEXEC)
        except Exception:
            pass
        return [bundled_exe], f"executable: {bundled_exe}"

    # 4. Check known DLL paths (framework-dependent, needs dotnet)
    dotnet = _find_dotnet()
    if dotnet:
        for path in _DDM_DLL_SEARCH_PATHS:
            if os.path.exists(path):
                # Verify runtimeconfig.json exists alongside the DLL
                rc_path = path.replace(".dll", ".runtimeconfig.json")
                if os.path.exists(rc_path):
                    return [dotnet, path], f"dotnet+dll: {path}"
                else:
                    logger.warning(f"DeckTools: DDM DLL found at {path} but missing runtimeconfig.json, skipping")

        bundled_dll = os.path.join(base, "deps", "DepotDownloaderMod.dll")
        if os.path.exists(bundled_dll):
            return [dotnet, bundled_dll], f"dotnet+dll: {bundled_dll}"

    # 5. Try extracting from ACCELA AppImage
    extracted = _extract_ddm_from_appimage()
    if extracted:
        if extracted.endswith(".dll"):
            # Check for dotnet again (may have been extracted from AppImage)
            dotnet = _find_dotnet()
            # Also check extracted dotnet
            extracted_dotnet = os.path.join(_DDM_CACHE_DIR, "dotnet", "dotnet")
            if not dotnet and os.path.exists(extracted_dotnet):
                dotnet = extracted_dotnet
            if dotnet:
                return [dotnet, extracted], f"dotnet+dll (extracted from AppImage): {extracted}"
        else:
            try:
                os.chmod(extracted, 0o755)
            except Exception:
                pass
            return [extracted], f"executable (extracted from AppImage): {extracted}"

    return [], ""


async def _auto_download_ddm() -> str:
    """Download the latest self-contained DepotDownloader binary from GitHub if not found.

    Returns the path to the downloaded executable, or "" on failure.
    """
    import zipfile
    import tempfile

    dest_exe = os.path.join(_DDM_CACHE_DIR, "DepotDownloaderMod")
    if os.path.exists(dest_exe):
        return dest_exe

    try:
        client = await ensure_http_client("DDM-downloader")
        resp = await client.get(
            "https://api.github.com/repos/SteamRE/DepotDownloader/releases/latest",
            headers={"Accept": "application/vnd.github+json"},
            timeout=15,
        )
        if resp.status_code != 200:
            logger.warning(f"DeckTools: GitHub API returned {resp.status_code} for DepotDownloader release")
            return ""

        data = resp.json()
        asset_url = ""
        for asset in data.get("assets", []):
            name = asset.get("name", "")
            if "linux" in name.lower() and "x64" in name.lower() and name.endswith(".zip"):
                asset_url = asset["browser_download_url"]
                break

        if not asset_url:
            logger.warning("DeckTools: No linux-x64 asset found in DepotDownloader release")
            return ""

        logger.info(f"DeckTools: Downloading DepotDownloader from {asset_url}")
        dl_resp = await client.get(asset_url, timeout=120, follow_redirects=True)
        if dl_resp.status_code != 200:
            logger.warning(f"DeckTools: Failed to download DepotDownloader: {dl_resp.status_code}")
            return ""

        os.makedirs(_DDM_CACHE_DIR, exist_ok=True)
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp:
            tmp.write(dl_resp.content)
            tmp_path = tmp.name

        try:
            with zipfile.ZipFile(tmp_path) as zf:
                for member in zf.namelist():
                    basename = os.path.basename(member)
                    if basename in ("DepotDownloader", "DepotDownloaderMod") and not member.endswith("/"):
                        with zf.open(member) as src, open(dest_exe, "wb") as dst:
                            dst.write(src.read())
                        os.chmod(dest_exe, 0o755)
                        logger.info(f"DeckTools: DepotDownloader extracted to {dest_exe}")
                        return dest_exe
            logger.warning("DeckTools: DepotDownloader executable not found inside zip")
        finally:
            try:
                os.remove(tmp_path)
            except Exception:
                pass

    except Exception as exc:
        logger.warning(f"DeckTools: Auto-download of DepotDownloader failed: {exc}")

    return ""


def _parse_lua_depots(lua_path: str) -> list[dict]:
    """Parse a stplug-in lua file to extract depot/manifest info.

    Returns list of dicts: [{"depot": int, "manifest": str, "token": str}, ...]
    """
    depots = []
    manifest_map: Dict[int, dict] = {}

    try:
        with open(lua_path, "r", encoding="utf-8") as f:
            content = f.read()
    except Exception:
        return depots

    # Parse addappid(depotid, type, "token") calls
    for m in re.finditer(r'addappid\(\s*(\d+)\s*,\s*\d+\s*,\s*"([^"]+)"\s*\)', content):
        depot_id = int(m.group(1))
        token = m.group(2)
        manifest_map.setdefault(depot_id, {})["depot"] = depot_id
        manifest_map[depot_id]["token"] = token

    # Parse setManifestid(depotid, "manifestid", ...) calls
    # Also match commented-out lines (--setManifestid) since _process_and_install_lua
    # comments them out to prevent Steam from showing an update button
    for m in re.finditer(r'(?:--\s*)?setManifestid\(\s*(\d+)\s*,\s*"(\d+)"', content):
        depot_id = int(m.group(1))
        manifest_id = m.group(2)
        manifest_map.setdefault(depot_id, {})["depot"] = depot_id
        manifest_map[depot_id]["manifest"] = manifest_id

    depots = [v for v in manifest_map.values() if "depot" in v and "manifest" in v]
    return depots



async def _fetch_depot_os_map(appid: int) -> dict:
    """Return {depot_id_int: "windows"|"linux"|"macos"|""} from steamcmd API."""
    try:
        client = await ensure_http_client("DepotOsMap")
        resp = await client.get(f"https://api.steamcmd.net/v1/info/{appid}", timeout=10)
        if resp.status_code != 200:
            return {}
        data = resp.json()
        if data.get("status") != "success":
            return {}
        app_depots = data.get("data", {}).get(str(appid), {}).get("depots", {})
        os_map: dict = {}
        for depot_id_str, depot_info in app_depots.items():
            if not depot_id_str.isdigit():
                continue
            oslist = depot_info.get("config", {}).get("oslist", "")
            # Use the declared OS; empty or multi-value means cross-platform
            os_map[int(depot_id_str)] = oslist if (oslist and "," not in oslist) else ""
        return os_map
    except Exception as e:
        logger.warning(f"DeckTools: Could not fetch depot OS map for {appid}: {e}")
        return {}


_DDM_STALL_SECONDS = 600


async def _fetch_depot_sizes(appid: int) -> Dict[int, int]:
    """{depot: bytes} of the public manifests, from the SteamCMD API (or {})."""
    try:
        client = await ensure_http_client("DepotSizes")
        resp = await client.get(f"https://api.steamcmd.net/v1/info/{appid}", timeout=10)
        if resp.status_code != 200:
            return {}
        data = resp.json()
        depots = data.get("data", {}).get(str(appid), {}).get("depots", {})
        sizes: Dict[int, int] = {}
        for depot_id, info in depots.items():
            if not str(depot_id).isdigit() or not isinstance(info, dict):
                continue
            public = (info.get("manifests") or {}).get("public")
            if isinstance(public, dict):
                try:
                    sizes[int(depot_id)] = int(public.get("size") or 0)
                except (TypeError, ValueError):
                    pass
        return sizes
    except Exception as exc:
        logger.info(f"DeckTools: depot sizes unavailable for {appid}: {exc}")
        return {}


async def _run_depot_download(appid: int, depots: list[dict], install_dir: str) -> None:
    """Run DepotDownloaderMod to download actual game files."""
    import tempfile
    from download_progress import MonotonicPercent, depot_weights, error_code, overall_percent

    cmd_prefix, ddm_desc = _find_ddm_executable()
    if not cmd_prefix:
        logger.info("DeckTools: DDM not found locally, attempting auto-download from GitHub...")
        _set_download_state(appid, {"depotProgress": "Downloading DepotDownloader..."})
        downloaded = await _auto_download_ddm()
        if downloaded:
            cmd_prefix, ddm_desc = _find_ddm_executable()

    if not cmd_prefix:
        appimage = _find_accela_appimage()
        if appimage:
            logger.error(
                f"DeckTools: ACCELA AppImage found at {appimage} but DepotDownloaderMod "
                "could not be extracted. Try reinstalling dependencies in Settings."
            )
            error_msg = error_code("ddm_missing_appimage")
        else:
            logger.error("DeckTools: DepotDownloaderMod not found (no executable or dotnet+dll)")
            error_msg = error_code("ddm_missing")
        _set_download_state(appid, {"status": "failed", "error": error_msg})
        return

    logger.info(f"DeckTools: Using DDM: {ddm_desc}")

    os.makedirs(install_dir, exist_ok=True)
    total_depots = len(depots)
    logger.info(f"DeckTools: Starting depot download for {appid}: {total_depots} depot(s) -> {install_dir}")

    depot_os_map = await _fetch_depot_os_map(appid)
    logger.info(f"DeckTools: Depot OS map for {appid}: {depot_os_map}")

    # Generate depot keys file (mistwalker_keys.vdf format: "depot_id;key\n")
    temp_dir = tempfile.gettempdir()
    keys_path = os.path.join(temp_dir, "mistwalker_keys.vdf")
    try:
        with open(keys_path, "w", encoding="utf-8") as kf:
            for depot_info in depots:
                token = depot_info.get("token", "")
                if token:
                    kf.write(f"{depot_info['depot']};{token}\n")
        logger.info(f"DeckTools: Wrote depot keys to {keys_path}")
    except Exception as e:
        logger.error(f"DeckTools: Failed to write depot keys: {e}")
        _set_download_state(appid, {"status": "failed", "error": error_code("depot_keys", e)})
        return

    # Overall bar: weighted by depot size, never moving backwards on a retry.
    depot_sizes = await _fetch_depot_sizes(appid)
    weights = depot_weights(depots, depot_sizes)
    overall = MonotonicPercent()
    total_size = sum(depot_sizes.get(int(d["depot"]), 0) for d in depots)
    _set_download_state(appid, {"depotPercent": 0, "depotTotalBytes": total_size})
    _dl_log(appid, f"depots: {[d['depot'] for d in depots]} total {total_size} bytes")

    # Find manifest files in depotcache
    steam_path = detect_steam_install_path() or user_path(".local/share/Steam")
    depotcache_dir = os.path.join(steam_path, "depotcache")

    # Set up clean environment (remove Steam runtime vars that break dotnet)
    clean_env = os.environ.copy()
    clean_env.pop("LD_LIBRARY_PATH", None)
    clean_env.pop("LD_PRELOAD", None)
    clean_env.pop("STEAM_RUNTIME", None)
    dotnet_path = _find_dotnet()
    if dotnet_path:
        clean_env["DOTNET_ROOT"] = os.path.dirname(dotnet_path)

    # Run DDM at a lower CPU priority so background downloads don't starve an
    # active game. nice deprioritizes DDM only under contention — download speed
    # is unaffected when the system is idle. (Issue #3)
    import shutil as _shutil
    nice_prefix = ["nice", "-n", "10"] if _shutil.which("nice") else []

    _DEPOT_MAX_RETRIES = 3
    _DEPOT_RETRY_DELAYS = [5, 15, 30]
    _AUTH_ERROR_MARKERS = ("access denied", "manifest not available", "no subscription", "purchase")
    _MANIFEST_UNAVAILABLE_MARKERS = (
        "no manifest request code",
        "unable to download manifest",
        "encountered 401",
        "manifest 401",
    )
    _DECRYPTION_ERROR_MARKERS = ("padding is invalid",)
    _FILE_LOCK_MARKERS = ("being used by another process", "ioexception: the process cannot access")

    for idx, depot_info in enumerate(depots):
        depot_id = depot_info["depot"]
        manifest_id = depot_info["manifest"]

        if _is_download_cancelled(appid):
            return

        # Find the manifest file in depotcache
        manifest_file = os.path.join(depotcache_dir, f"{depot_id}_{manifest_id}.manifest")
        has_local_manifest = os.path.exists(manifest_file)

        # Use per-depot OS: windows depot gets -os windows, linux gets -os linux,
        # cross-platform (empty oslist) gets no -os flag so all files are downloaded
        depot_os = depot_os_map.get(depot_id, "")
        cmd = nice_prefix + cmd_prefix + [
            "-app", str(appid),
            "-depot", str(depot_id),
            "-manifest", str(manifest_id),
            "-dir", install_dir,
            "-max-downloads", "8",
        ]
        if depot_os:
            cmd.extend(["-os", depot_os])

        if has_local_manifest:
            cmd.extend(["-manifestfile", manifest_file])
            logger.info(f"DeckTools: Using manifest file: {manifest_file}")

        try:
            if os.path.getsize(keys_path) > 0:
                cmd.extend(["-depotkeys", keys_path])
        except Exception:
            pass

        # Note: -validate intentionally omitted — it opens all existing game files to check
        # hashes, which causes IOException when Steam has any file open between retries.

        depot_succeeded = False

        for attempt in range(_DEPOT_MAX_RETRIES):
            if attempt > 0:
                delay = _DEPOT_RETRY_DELAYS[min(attempt - 1, len(_DEPOT_RETRY_DELAYS) - 1)]
                logger.info(f"DeckTools: Retrying depot {depot_id} (attempt {attempt + 1}/{_DEPOT_MAX_RETRIES}) after {delay}s")
                _set_download_state(appid, {
                    "depotProgress": f"Depot {idx+1}/{total_depots}: retry {attempt+1} in {delay}s...",
                })
                await asyncio.sleep(delay)
                if _is_download_cancelled(appid):
                    return

            attempt_label = f" (attempt {attempt+1})" if attempt > 0 else ""
            _set_download_state(appid, {
                "status": "depot_download",
                "depotProgress": f"Depot {idx+1}/{total_depots}{attempt_label}",
                "currentDepot": depot_id,
                "depotPercent": overall.update(overall_percent(weights, idx, 0)),
            })
            _dl_log(appid, f"depot {depot_id} manifest {manifest_id}{attempt_label}")

            logger.info(f"DeckTools: DepotDownloader cmd{attempt_label}: {' '.join(cmd)}")

            depot_output = []

            try:
                process = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    env=clean_env,
                )

                percent_re = re.compile(r"(\d{1,3}(?:\.\d{1,2})?)%")
                last_line = ""
                padding_error_count = 0
                _PADDING_ERROR_THRESHOLD = 5
                killed_for_padding = False
                stalled = False

                while True:
                    try:
                        line = await asyncio.wait_for(process.stdout.readline(),
                                                      timeout=_DDM_STALL_SECONDS)
                    except asyncio.TimeoutError:
                        # Silent for too long: hung, not slow (a slow link still
                        # prints progress). Kill it and let the retry loop decide.
                        logger.warning(
                            f"DeckTools: Depot {depot_id} produced no output for "
                            f"{_DDM_STALL_SECONDS}s, killing DDM"
                        )
                        _dl_log(appid, f"depot {depot_id} stalled, killed")
                        stalled = True
                        process.kill()
                        break
                    if not line:
                        break

                    if _is_download_cancelled(appid):
                        process.kill()
                        return

                    clean_line = line.decode("utf-8", errors="replace").strip()
                    if clean_line:
                        last_line = clean_line
                        clean_lower = clean_line.lower()
                        depot_output.append(clean_lower)
                        logger.info(f"DeckTools: DDM[{depot_id}]: {clean_line}")

                        if "padding is invalid" in clean_lower:
                            padding_error_count += 1
                            if padding_error_count >= _PADDING_ERROR_THRESHOLD:
                                logger.warning(
                                    f"DeckTools: Depot {depot_id} — too many decryption errors "
                                    f"({padding_error_count}), killing DDM early"
                                )
                                killed_for_padding = True
                                process.kill()
                                break
                        m = percent_re.search(clean_line)
                        if m:
                            pct = float(m.group(1))
                            _set_download_state(appid, {
                                "depotPercent": overall.update(overall_percent(weights, idx, pct)),
                                "depotProgress": f"Depot {idx+1}/{total_depots}: {pct:.0f}%{attempt_label}",
                            })
                        elif "%" not in clean_line:
                            _set_download_state(appid, {
                                "depotProgress": f"Depot {idx+1}/{total_depots}: {clean_line[:60]}{attempt_label}",
                            })

                await process.wait()
                rc = process.returncode
                logger.info(f"DeckTools: DepotDownloader depot {depot_id} exit code: {rc}, last output: {last_line}")

                # Give the OS a moment to release file handles after a killed process
                if killed_for_padding:
                    await asyncio.sleep(3)

                full_log = "\n".join(depot_output)
                auth_error = any(x in full_log for x in _AUTH_ERROR_MARKERS)
                manifest_unavailable = any(x in full_log for x in _MANIFEST_UNAVAILABLE_MARKERS)
                decryption_error = any(x in full_log.lower() for x in _DECRYPTION_ERROR_MARKERS)
                file_lock_error = any(x in full_log.lower() for x in _FILE_LOCK_MARKERS)

                if decryption_error:
                    # Wrong depot key — retrying won't help, skip and continue with others
                    logger.warning(
                        f"DeckTools: Depot {depot_id} skipped — decryption failed (wrong key from API). "
                        f"Game will run via Proton if Windows depot succeeded."
                    )
                    break

                if file_lock_error:
                    # Steam (or a previous DDM process) has a game file open. Retrying with
                    # -validate would hit the same lock. Skip this depot as non-fatal — the
                    # partially downloaded files are still usable via Proton.
                    logger.warning(
                        f"DeckTools: Depot {depot_id} skipped — file locked by another process "
                        f"(Steam may be indexing the game directory). Proton fallback active."
                    )
                    break

                if auth_error or manifest_unavailable:
                    if not has_local_manifest:
                        # Enriched depot (added from SteamCMD, no local manifest) — non-fatal
                        logger.warning(
                            f"DeckTools: Depot {depot_id} skipped — manifest not available anonymously "
                            f"(enriched depot, game will run via Proton)"
                        )
                        break  # skip this depot, continue with others
                    error_msg = f"Access denied for depot {depot_id} (auth required)"
                    logger.warning(f"DeckTools: {error_msg} — not retrying")
                    _dl_log(appid, f"depot {depot_id}: {error_msg}")
                    _set_download_state(appid, {"status": "failed", "error": error_code("depot_denied", depot_id)})
                    return

                if rc != 0:
                    error_msg = "stalled" if stalled else (last_line if last_line else f"exit code {rc}")
                    _dl_log(appid, f"depot {depot_id} attempt {attempt+1} failed: {error_msg}")
                    logger.warning(f"DeckTools: Depot {depot_id} failed (attempt {attempt+1}): {error_msg}")
                    if attempt < _DEPOT_MAX_RETRIES - 1:
                        continue  # retry
                    if not has_local_manifest:
                        # Enriched depot without local manifest — non-fatal
                        logger.warning(f"DeckTools: Depot {depot_id} skipped after {_DEPOT_MAX_RETRIES} attempts (enriched, non-fatal)")
                        break
                    _set_download_state(appid, {
                        "status": "failed",
                        "error": error_code("depot_stalled" if stalled else "depot_failed", depot_id),
                    })
                    return

                # Success
                depot_succeeded = True
                break

            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(f"DeckTools: Depot {depot_id} error (attempt {attempt+1}): {e}")
                if attempt < _DEPOT_MAX_RETRIES - 1:
                    continue
                _set_download_state(appid, {
                    "status": "failed",
                    "error": error_code("depot_failed", depot_id),
                })
                return

        if not depot_succeeded:
            return

    # Clean up temp keys file
    try:
        if os.path.exists(keys_path):
            os.remove(keys_path)
    except Exception:
        pass

    logger.info(f"DeckTools: All depots downloaded for {appid} -> {install_dir}")

    # NOTE: DDM creates subdirectories like "GameName_windows/" — do NOT flatten them.
    # Steam's launch config expects executables inside those subdirectories.

    # Fix file ownership: Decky runs as root but Steam runs as deck user
    try:
        import subprocess
        subprocess.run(
            ["chown", "-R", user_owner(), install_dir],
            timeout=120, capture_output=True,
        )
        logger.info(f"DeckTools: Fixed ownership of {install_dir} to {user_owner()}")
    except Exception as chown_exc:
        logger.warning(f"DeckTools: chown failed for {install_dir}: {chown_exc}")


async def _restart_steam_delayed(delay: int = 5) -> None:
    """Restart Steam after a delay. On Steam Deck Game Mode, Steam auto-restarts.
    Also restarts plugin_loader afterwards so Decky comes back cleanly."""
    await asyncio.sleep(delay)
    try:
        import subprocess
        logger.info("DeckTools: Restarting Steam...")
        subprocess.Popen(
            ["steam", "-shutdown"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception as e:
        logger.warning(f"DeckTools: Failed to restart Steam: {e}")
        return



def _get_dir_size(path: str) -> int:
    """Calculate total size of all files in a directory tree."""
    total = 0
    for dirpath, _dirnames, filenames in os.walk(path):
        for f in filenames:
            fp = os.path.join(dirpath, f)
            try:
                total += os.path.getsize(fp)
            except OSError:
                pass
    return total


def _chmod_linux_binaries(install_dir: str) -> None:
    """Set executable permissions on Linux binaries (like ACCELA's _run_chmod_recursive)."""
    import stat
    if not os.path.isdir(install_dir):
        return
    chmod_count = 0
    # Known Linux binary extensions and ELF magic
    binary_exts = {".sh", ".x86", ".x86_64", ".so", ""}
    for dirpath, _dirnames, filenames in os.walk(install_dir):
        for fname in filenames:
            fpath = os.path.join(dirpath, fname)
            try:
                _, ext = os.path.splitext(fname)
                should_chmod = False
                if ext.lower() in (".sh", ".x86", ".x86_64"):
                    should_chmod = True
                elif ext == "":
                    # Check if ELF binary
                    try:
                        with open(fpath, "rb") as bf:
                            magic = bf.read(4)
                        if magic == b"\x7fELF":
                            should_chmod = True
                    except Exception:
                        pass
                if should_chmod:
                    st = os.stat(fpath)
                    new_mode = st.st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
                    if new_mode != st.st_mode:
                        os.chmod(fpath, new_mode)
                        chmod_count += 1
            except Exception:
                pass
    if chmod_count > 0:
        logger.info(f"DeckTools: Set executable permissions on {chmod_count} files in {install_dir}")


async def _fetch_public_buildid(appid: int) -> str:
    """Public branch buildid from SteamCMD, or "0" when unknown."""
    try:
        client = await ensure_http_client("buildid")
        resp = await client.get(f"https://api.steamcmd.net/v1/info/{appid}", timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            if data.get("status") == "success":
                bid = (data.get("data", {}).get(str(appid), {}).get("depots", {})
                       .get("branches", {}).get("public", {}).get("buildid"))
                if bid:
                    logger.info(f"DeckTools: Fetched buildid {bid} for {appid}")
                    return str(bid)
    except Exception as exc:
        logger.warning(f"DeckTools: Failed to fetch buildid for {appid}: {exc}")
    return "0"


def _create_or_update_appmanifest(appid: int, install_dir: str, depots: list[dict], game_name: str = "", target_library_path: str = "", buildid: str = "0") -> None:
    """Create or overwrite the appmanifest ACF (matching ACCELA's _create_acf_file exactly).

    Key differences from previous version:
    - InstalledDepots is EMPTY on Linux (ACCELA line 770)
    - Adds platform_override for Windows depots on Linux
    - Calls chmod on Linux binaries
    - Triggers Steam restart

    If target_library_path is given, the ACF is written to that library's steamapps/.
    """
    steam_path = detect_steam_install_path() or user_path(".local/share/Steam")
    library_base = target_library_path if target_library_path and os.path.isdir(target_library_path) else steam_path
    acf_path = os.path.join(library_base, "steamapps", f"appmanifest_{appid}.acf")

    # Derive installdir from actual download directory basename
    install_folder_name = os.path.basename(install_dir.rstrip("/\\"))
    if not install_folder_name:
        install_folder_name = f"app_{appid}"

    # Resolve game name: param > existing ACF > fallback
    if not game_name and os.path.exists(acf_path):
        try:
            with open(acf_path, "r", encoding="utf-8") as f:
                old = f.read()
            m = re.search(r'"name"\s+"([^"]+)"', old)
            if m:
                game_name = m.group(1)
        except Exception:
            pass
    if not game_name:
        game_name = install_folder_name

    size_on_disk = _get_dir_size(install_dir)

    # Fetch real buildid from SteamCMD API so Steam doesn't show "Update" button.
    # buildid=0 causes Steam to detect a version mismatch and set StateFlags 6.
    # The real public buildid (fetched async by the caller) keeps Steam from
    # seeing a version mismatch: buildid=0 makes it set StateFlags 6 ("Update").
    buildid = str(buildid or "0")

    # InstalledDepots — populate with real depot/manifest data.
    # Empty causes UpdateResult 8 ("content still encrypted").
    # Steam rewriting StateFlags to 6 is blocked by making the ACF read-only.
    depot_entries = ""
    for d in depots:
        depot_id = d.get("depot", "")
        manifest_id = d.get("manifest", "")
        size = d.get("size", 0)
        if depot_id and manifest_id:
            depot_entries += (
                f'\t\t"{depot_id}"\n'
                f'\t\t{{\n'
                f'\t\t\t"manifest"\t\t"{manifest_id}"\n'
                f'\t\t\t"size"\t\t"{size}"\n'
                f'\t\t}}\n'
            )
    installed_depots_str = f'\t"InstalledDepots"\n\t{{\n{depot_entries}\t}}'

    # Platform config — detect if game has Windows .exe files (needs Proton override).
    # DDM places files in subdirs like "GameName_windows/", so we walk recursively.
    has_exe = False
    has_linux_binary = False
    if os.path.isdir(install_dir):
        for _root, _dirs, files in os.walk(install_dir):
            for fname in files:
                fl = fname.lower()
                if fl.endswith(".exe"):
                    has_exe = True
                if fl.endswith(".sh") or fl.endswith(".x86_64") or fl.endswith(".x86"):
                    has_linux_binary = True
            if has_exe or has_linux_binary:
                break  # found enough, stop early

    if has_exe and not has_linux_binary:
        # Windows game on Linux — needs Proton (like ACCELA line 719-730)
        platform_config = (
            '\t"UserConfig"\n'
            '\t{\n'
            '\t\t"platform_override_dest"\t\t"linux"\n'
            '\t\t"platform_override_source"\t\t"windows"\n'
            '\t}\n'
            '\t"MountedConfig"\n'
            '\t{\n'
            '\t\t"platform_override_dest"\t\t"linux"\n'
            '\t\t"platform_override_source"\t\t"windows"\n'
            '\t}'
        )
    else:
        # Native Linux or unknown — empty config (ACCELA line 733/738)
        platform_config = '\t"UserConfig"\n\t{\n\t}\n\t"MountedConfig"\n\t{\n\t}'

    acf_content = (
        '"AppState"\n'
        "{\n"
        f'\t"appid"\t\t"{appid}"\n'
        f'\t"Universe"\t\t"1"\n'
        f'\t"name"\t\t"{game_name}"\n'
        f'\t"StateFlags"\t\t"4"\n'
        f'\t"installdir"\t\t"{install_folder_name}"\n'
        f'\t"SizeOnDisk"\t\t"{size_on_disk}"\n'
        f'\t"buildid"\t\t"{buildid}"\n'
        f"{installed_depots_str}\n"
        f"{platform_config}\n"
        "}"
    )

    try:
        os.makedirs(os.path.dirname(acf_path), exist_ok=True)
        tmp_path = acf_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(acf_content)
        os.replace(tmp_path, acf_path)
        try:
            import subprocess
            subprocess.run(["chown", user_owner(), acf_path], timeout=10, capture_output=True)
            # Make read-only so Steam cannot rewrite StateFlags/UpdateResult
            os.chmod(acf_path, 0o444)
        except Exception:
            pass
        logger.info(
            f"DeckTools: Created appmanifest {acf_path}: "
            f"installdir={install_folder_name}, StateFlags=4, "
            f"SizeOnDisk={size_on_disk}, platform={'windows_override' if has_exe and not has_linux_binary else 'native'}"
        )
    except Exception as e:
        logger.error(f"DeckTools: Failed to write appmanifest: {e}")

    # Set executable permissions for Linux binaries (like ACCELA's _set_linux_binary_permissions)
    _chmod_linux_binaries(install_dir)


async def repair_appmanifest(appid: int) -> dict:
    """Repair a broken appmanifest ACF for an existing game (without re-downloading).

    This mirrors what ACCELA does: create a correct ACF from scratch,
    set Linux binary permissions, and restart Steam.
    """
    from steam_utils import get_steam_libraries
    libraries = get_steam_libraries()
    
    install_dir = ""
    game_name = ""
    found_lib_path = ""

    api_installdir = await _fetch_installdir_from_api(appid)
    try:
        fetched_name = await fetch_app_name(appid)
    except Exception:
        fetched_name = ""

    main_steam_path = detect_steam_install_path() or user_path(".local/share/Steam")
    if not libraries:
        libraries = [{"path": main_steam_path}]

    for lib in libraries:
        lib_path = lib.get("path", "") if isinstance(lib, dict) else str(lib)
        if not lib_path or not os.path.exists(lib_path):
            continue

        common_path = os.path.join(lib_path, "steamapps", "common")
        acf_path = os.path.join(lib_path, "steamapps", f"appmanifest_{appid}.acf")

        if api_installdir and not install_dir:
            candidate = os.path.join(common_path, api_installdir)
            if os.path.exists(candidate):
                install_dir = candidate
                found_lib_path = lib_path
                logger.info(f"DeckTools: repair - found dir via API: {install_dir}")

        if os.path.exists(acf_path) and not install_dir:
            try:
                import re
                with open(acf_path, "r", encoding="utf-8") as f:
                    content = f.read()
                m_name = re.search(r'"name"\s+"([^"]+)"', content)
                if m_name:
                    game_name = m_name.group(1)
                m_dir = re.search(r'"installdir"\s+"([^"]+)"', content)
                if m_dir:
                    candidate = os.path.join(common_path, m_dir.group(1))
                    if os.path.exists(candidate):
                        install_dir = candidate
                        found_lib_path = lib_path
                        logger.info(f"DeckTools: repair - found dir via ACF: {install_dir}")
            except Exception:
                pass

        if not install_dir and fetched_name and os.path.exists(common_path):
            name_lower = fetched_name.lower().strip()
            for d in os.listdir(common_path):
                if d.lower().startswith(name_lower[:15]) or name_lower.startswith(d.lower()[:15]):
                    candidate = os.path.join(common_path, d)
                    if os.path.exists(candidate):
                        install_dir = candidate
                        found_lib_path = lib_path
                        logger.info(f"DeckTools: repair - found dir via scanning: {install_dir}")
                        break

        if install_dir:
            break

    if not install_dir:
        return {"success": False, "error": f"Game directory not found for AppID {appid} in any library"}

    if not game_name:
        game_name = fetched_name or os.path.basename(install_dir)

    lua_path = os.path.join(main_steam_path, "config", "stplug-in", f"{appid}.lua")
    depots = []
    if os.path.exists(lua_path):
        depots = _parse_lua_depots(lua_path)

    # ACCELA original logic creates appmanifest
    buildid = await _fetch_public_buildid(appid)
    await asyncio.get_running_loop().run_in_executor(None, lambda: _create_or_update_appmanifest(
        appid,
        install_dir,
        depots,
        game_name,
        target_library_path=found_lib_path,
        buildid=buildid
    ))

    return {
        "success": True,
        "installdir": os.path.basename(install_dir),
        "game_name": game_name,
        "message": "Appmanifest repaired.",
    }


# ---------------------------------------------------------------------------
# Multi-source aggregation (smart merge)
# ---------------------------------------------------------------------------

_MANIFEST_NAME_RE = re.compile(r"^(\d+)_(\d+)\.manifest$", re.IGNORECASE)

_SMART_SOURCES_FILE = "smart_sources.txt"


def _smart_sources_enabled() -> bool:
    """Whether to aggregate every source (default) or use first-success.

    The escape hatch exists because a source that starts serving bad keys would
    otherwise poison every merge; turning this off restores the old behaviour
    without a plugin downgrade.
    """
    value = read_text(data_path(_SMART_SOURCES_FILE)).strip().lower()
    return value not in ("0", "false", "off", "no")


def set_smart_sources(enabled: bool) -> dict:
    """Persist the smart-sources toggle."""
    try:
        write_text(data_path(_SMART_SOURCES_FILE), "1" if enabled else "0")
        return {"success": True, "enabled": bool(enabled)}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def get_smart_sources() -> dict:
    """Read the smart-sources toggle."""
    return {"success": True, "enabled": _smart_sources_enabled()}

# Per-source ceiling while aggregating. A dead source must not hold the whole
# merge hostage, and every source is fetched in parallel anyway.
_SOURCE_FETCH_TIMEOUT = 30


def _build_source_request(api: dict, appid: int) -> tuple[str, dict, int, int]:
    """Return (url, headers, success_code, unavailable_code) for one API entry.

    Credentials never travel in the URL: Hubcap's api_key is moved out of the
    query string into an Authorization header so it cannot end up in a log line.
    """
    template = api.get("url", "")
    url = template.replace("<appid>", str(appid))
    headers = {"User-Agent": USER_AGENT}

    if "hubcapmanifest.com" in url or "morrenus.xyz" in url:
        from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
        parts = urlsplit(url)
        remaining = []
        token = ""
        for key, value in parse_qsl(parts.query, keep_blank_values=True):
            if key == "api_key":
                token = value
            else:
                remaining.append((key, value))
        url = urlunsplit((parts.scheme, parts.netloc, parts.path,
                          urlencode(remaining), parts.fragment))
        if token:
            headers["Authorization"] = f"Bearer {token}"

    if "ryuu.lol" in url:
        ryuu = ryuu_headers()
        if ryuu:
            headers.update(ryuu)
        else:
            logger.warning("DeckTools: Ryuu API detected but ryuu_cookie.txt not found or empty!")

    return (url, headers,
            int(api.get("success_code", 200)),
            int(api.get("unavailable_code", 404)))


def _looks_like_zip(blob: bytes) -> bool:
    return blob[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")


def _bundle_from_zip(appid: int, name: str, index: int, blob: bytes):
    """Turn one source's zip into a SourceBundle, or None when unusable.

    Manifest binaries are validated here rather than on write: a file whose
    content does not match the depot/gid its name promises never reaches the
    selection step, let alone depotcache.
    """
    import io
    import zipfile
    from smart_merge import ManifestItem, SourceBundle, parse_manifest_header

    try:
        archive = zipfile.ZipFile(io.BytesIO(blob))
    except Exception as exc:
        logger.warning(f"DeckTools: source '{name}' is not a readable zip: {exc}")
        return None

    with archive:
        entries = archive.namelist()

        lua_names = [n for n in entries if re.fullmatch(r"\d+\.lua", _zip_basename(n))]
        chosen = next((n for n in lua_names if _zip_basename(n) == f"{appid}.lua"), None)
        if chosen is None and lua_names:
            chosen = lua_names[0]
        if not chosen:
            logger.warning(f"DeckTools: source '{name}' has no numeric .lua ({len(entries)} entries)")
            return None

        try:
            lua_text = archive.read(chosen).decode("utf-8", errors="replace")
        except Exception as exc:
            logger.warning(f"DeckTools: source '{name}' lua unreadable: {exc}")
            return None

        manifests = []
        for entry in entries:
            match = _MANIFEST_NAME_RE.match(_zip_basename(entry))
            if not match:
                continue
            depot_id, gid = int(match.group(1)), match.group(2)
            try:
                data = archive.read(entry)
            except Exception:
                continue
            meta = parse_manifest_header(data, depot_id, gid)
            if meta is None:
                logger.warning(
                    f"DeckTools: source '{name}' shipped an invalid manifest {depot_id}_{gid}, dropping it"
                )
                continue
            manifests.append(ManifestItem(
                depot=meta.depot, gid=meta.gid, data=data,
                creation_time=meta.creation_time,
                priority=index, source_index=index, source_name=name,
            ))

    return SourceBundle(name=name, index=index, priority=index,
                        lua_text=lua_text, manifests=manifests)


async def _fetch_source(appid: int, api: dict, index: int):
    """Fetch one API and return (SourceBundle | None, status_dict)."""
    name = api.get("name", "Unknown")
    status = {"name": name, "status": "error", "bytes": 0, "error": ""}

    try:
        url, headers, success_code, unavailable_code = _build_source_request(api, appid)
    except Exception as exc:
        status["error"] = str(exc)
        return None, status

    client = await ensure_http_client("download")
    logger.info(f"DeckTools: [{index}] fetching source '{name}'")

    try:
        resp = await client.get(url, headers=headers, follow_redirects=True,
                                timeout=_SOURCE_FETCH_TIMEOUT)
        code = resp.status_code
        if code == unavailable_code:
            status["status"] = "missing"
            logger.info(f"DeckTools: source '{name}' does not have {appid} ({code})")
            return None, status
        if code != success_code:
            from sources import classify_limit
            status["error"] = f"HTTP {code}"
            limit = classify_limit(code, resp.text[:2000])
            if limit:
                status["status"] = limit
                logger.warning(f"DeckTools: source '{name}' is limited ({limit}, HTTP {code})")
                return None, status
            if "ryuu.lol" in url and code in (401, 403):
                status["status"] = "unauthorized"
                logger.warning(f"DeckTools: Ryuu access denied ({code}). Check if cookie expired.")
            logger.info(f"DeckTools: source '{name}' returned {code}")
            return None, status

        blob = resp.content
        status["bytes"] = len(blob)

        if not _looks_like_zip(blob):
            preview = blob[:100].decode("utf-8", errors="ignore")
            if "Login required" in preview or "Sign in" in preview:
                status["status"] = "unauthorized"
                status["error"] = "login required"
                logger.error("DeckTools: Ryuu site asked for login. Cookie is invalid or expired.")
            else:
                status["error"] = "not a zip"
                logger.warning(f"DeckTools: source '{name}' returned non-zip ({len(blob)} bytes)")
            return None, status

        bundle = _bundle_from_zip(appid, name, index, blob)
        if bundle is None:
            status["error"] = "no usable lua"
            return None, status

        status["status"] = "ok"
        return bundle, status

    except Exception as exc:
        status["error"] = str(exc)
        logger.warning(f"DeckTools: source '{name}' failed: {exc}")
        return None, status


def _sources_error(statuses: list) -> str:
    """The most useful reason when no source returned anything usable.

    Something the user can act on (a quota, a credential) beats "not found".
    """
    def names(*wanted):
        return ", ".join(s["name"] for s in statuses if s.get("status") in wanted)

    for code, wanted in (("daily_limit", ("daily_limit", "quota_exhausted")),
                         ("rate_limited", ("rate_limited",)),
                         ("source_auth", ("unauthorized",)),
                         ("source_locked", ("locked",))):
        found = names(*wanted)
        if found:
            return error_code(code, found)
    return error_code("not_available")


def _source_lock(api: dict) -> str:
    """Credential a source is missing ("" when it can be used as is)."""
    from sources import credential_lock
    return credential_lock(api, bool(load_ryu_cookie().strip()))


async def _fetch_or_skip(appid: int, api: dict, index: int):
    """_fetch_source, except a source missing its credential is not contacted."""
    lock = _source_lock(api)
    if lock:
        return None, {"name": api.get("name", "Unknown"), "status": "locked",
                      "bytes": 0, "error": lock}
    return await _fetch_source(appid, api, index)


async def _collect_sources(appid: int, apis: list) -> tuple[list, list]:
    """Fetch every enabled API in parallel. Returns (bundles, per-source status)."""
    results = await asyncio.gather(
        *(_fetch_or_skip(appid, api, index) for index, api in enumerate(apis)),
        return_exceptions=True,
    )

    bundles, statuses = [], []
    for index, item in enumerate(results):
        if isinstance(item, BaseException):
            statuses.append({
                "name": apis[index].get("name", "Unknown"),
                "status": "error", "bytes": 0, "error": str(item),
            })
            continue
        bundle, status = item
        statuses.append(status)
        if bundle is not None:
            bundles.append(bundle)

    # Preserve api.json order: it is the merge priority, not arrival order.
    bundles.sort(key=lambda b: b.index)
    return bundles, statuses


# ---------------------------------------------------------------------------
# Availability check (before the user presses Download)
# ---------------------------------------------------------------------------

_AVAILABILITY_TTL = 300
_AVAILABILITY_PROBE_TIMEOUT = 8
_AVAILABILITY_CACHE: Dict[int, tuple] = {}


async def _probe_source(appid: int, api: dict) -> dict:
    """One source's availability, without downloading the archive.

    A GET with ``Range: bytes=0-0`` is used instead of HEAD, which several of
    these hosts reject. The body is never read, so a server that ignores the
    range still costs only the response headers.
    """
    from sources import classify_probe
    name = api.get("name", "Unknown")
    entry = {"name": name, "status": "error", "code": None, "lockReason": ""}

    lock = _source_lock(api)
    if lock:
        entry.update(status="locked", lockReason=lock)
        return entry

    try:
        url, headers, _success, _unavailable = _build_source_request(api, appid)
        headers = dict(headers, Range="bytes=0-0")
        client = await ensure_http_client("Availability")
        async with client.stream("GET", url, headers=headers,
                                 timeout=_AVAILABILITY_PROBE_TIMEOUT) as resp:
            code = resp.status_code
    except Exception as exc:
        logger.info(f"DeckTools: availability probe '{name}' failed: {exc}")
        return entry

    entry["code"] = code
    entry["status"] = classify_probe(api, code)
    return entry


def clear_availability_cache() -> None:
    """Forget cached probes: sources or credentials changed."""
    _AVAILABILITY_CACHE.clear()


async def check_apis_for_app(appid: int, force: bool = False) -> dict:
    """Which enabled sources have a game, cached for five minutes per appid."""
    try:
        appid = int(appid)
    except (TypeError, ValueError):
        return {"success": False, "error": "Invalid appid"}

    now = time.time()
    cached = _AVAILABILITY_CACHE.get(appid)
    if cached and not force and now - cached[0] < _AVAILABILITY_TTL:
        return {"success": True, "apis": cached[1], "cached": True}

    apis = load_api_manifest()
    if not apis:
        return {"success": True, "apis": []}

    results = await asyncio.gather(
        *(_probe_source(appid, api) for api in apis), return_exceptions=True,
    )
    entries = []
    for api, result in zip(apis, results):
        if isinstance(result, BaseException):
            entries.append({"name": api.get("name", "Unknown"), "status": "error",
                            "code": None, "lockReason": ""})
        else:
            entries.append(result)

    _AVAILABILITY_CACHE[appid] = (now, entries)
    return {"success": True, "apis": entries, "cached": False}


async def _fetch_depot_info(appid: int) -> dict:
    """Depot map from the SteamCMD API, or empty when unavailable.

    Upstream parses the binary appinfo.vdf for this; the SteamCMD API hands the
    same fields over as JSON and we already depend on it elsewhere.
    """
    from smart_merge import depot_info_from_steamcmd
    try:
        client = await ensure_http_client("DepotInfo")
        resp = await client.get(f"https://api.steamcmd.net/v1/info/{appid}", timeout=10)
        if resp.status_code != 200:
            return {}
        payload = resp.json()
        if payload.get("status") != "success":
            return {}
        return depot_info_from_steamcmd(appid, payload)
    except Exception as exc:
        logger.warning(f"DeckTools: could not fetch depot info for {appid}: {exc}")
        return {}


def _install_merged_lua(appid: int, evaluation, selected: dict) -> str:
    """Write the selected manifests into depotcache and the merged lua on disk.

    Mirrors what ``_process_and_install_lua`` does for a single zip, but the
    content comes from the merge instead of one source's archive.
    """
    from smart_merge import emit_lua, manifest_references

    base_path = detect_steam_install_path() or ""
    depotcache_dir = os.path.join(base_path, "depotcache")
    target_dir = os.path.join(base_path, "config", "stplug-in")
    os.makedirs(depotcache_dir, exist_ok=True)
    os.makedirs(target_dir, exist_ok=True)

    for depot, item in selected.items():
        if not item.data:
            continue
        out_path = os.path.join(depotcache_dir, f"{depot}_{item.gid}.manifest")
        tmp_path = f"{out_path}.tmp"
        with open(tmp_path, "wb") as handle:
            handle.write(item.data)
        os.replace(tmp_path, out_path)
        logger.info(f"DeckTools: wrote manifest {depot}_{item.gid} (from {item.source_name})")

    lua_text = emit_lua(appid, evaluation.result)

    # setManifestid pins the version and makes Steam show an "Update" button, so
    # they go in commented — the pin still survives for _parse_lua_depots, which
    # reads commented lines on purpose.
    manifest_ids = {depot: item.gid for depot, item in selected.items()}
    # Depots a source referenced in its .lua without shipping the binary still
    # need their manifest id, or _parse_lua_depots drops them from the download
    # (the single-source flow kept every setManifestid line it received).
    for depot, gid in manifest_references(evaluation.sources,
                                          evaluation.current_gids).items():
        manifest_ids.setdefault(depot, gid)
    manifest_lines = "".join(
        f'--setManifestid({depot},"{gid}",0)\n'
        for depot, gid in sorted(manifest_ids.items())
    )
    lua_text = lua_text + manifest_lines

    dest_file = os.path.join(target_dir, f"{appid}.lua")
    tmp_file = f"{dest_file}.tmp"
    with open(tmp_file, "w", encoding="utf-8") as handle:
        handle.write(lua_text)
    os.replace(tmp_file, dest_file)
    logger.info(f"DeckTools: installed merged lua -> {dest_file}")
    return dest_file


async def _finalize_install(appid: int, target_library_path: str, source_label: str) -> None:
    """Everything that happens once the .lua is on disk.

    SLSsteam config, the DepotDownloaderMod run, the ACF, the Proton forcing
    and the update snapshot. Shared by the merged path and the legacy
    single-source path so the two can never drift apart.
    """
    name = source_label
    fetched_name = f"Unknown ({appid})"
    try:
        fetched_name = await fetch_app_name(appid) or fetched_name
        _append_loaded_app(appid, fetched_name)
        _log_appid_event(f"ADDED - {name}", appid, fetched_name)
    except Exception:
        pass

    # Auto-configure SLSsteam so the game appears in Steam library
    _set_download_state(appid, {"status": "configuring"})
    try:
        from slssteam_ops import add_game_token, add_game_dlcs, add_to_additional_apps, write_depot_decryption_keys
        r0 = add_to_additional_apps(appid)
        logger.info(f"DeckTools: SLSsteam add_to_additional_apps({appid}): {r0}")
        r2 = add_game_token(appid)
        logger.info(f"DeckTools: SLSsteam add_game_token({appid}): {r2}")

        # Write DecryptionKey entries from the installed lua into config.vdf
        # so Steam can decrypt the depot without needing SLSsteam injected
        try:
            lua_path_now = _get_download_state(appid).get("installedPath", "")
            if not lua_path_now:
                _steam_base = detect_steam_install_path()
                lua_path_now = os.path.join(_steam_base or "", "config", "stplug-in", f"{appid}.lua")
            if os.path.exists(lua_path_now):
                import re as _re
                with open(lua_path_now, "r", encoding="utf-8") as _lf:
                    _lua = _lf.read()
                _depot_keys = {}
                for _m in _re.finditer(r'addappid\(\s*(\d+)\s*,\s*\d+\s*,\s*"([0-9a-fA-F]{64})"', _lua):
                    _depot_keys[_m.group(1)] = _m.group(2)
                if _depot_keys:
                    _dk_result = write_depot_decryption_keys(_depot_keys)
                    logger.info(f"DeckTools: write_depot_decryption_keys: {_dk_result}")
        except Exception as _dk_exc:
            logger.warning(f"DeckTools: DecryptionKey write failed: {_dk_exc}")

        r3 = await add_game_dlcs(appid)
        logger.info(f"DeckTools: SLSsteam add_game_dlcs({appid}): {r3}")
    except Exception as sls_exc:
        logger.warning(f"DeckTools: SLSsteam config partial: {sls_exc}")

    # Download actual game files via DepotDownloader
    if _is_download_cancelled(appid):
        raise RuntimeError("cancelled")

    # Engine "steam" (opt-in, slsteam-moon only): the .lua and manifests are
    # provisioned, so Steam downloads the content itself, writes the ACF and
    # gets the keys from the runtime.  No DDM, no hand-written ACF.
    from runtime import current_engine
    if current_engine() == "steam":
        logger.info(f"DeckTools: {appid} provisioned for a native Steam install")
        _set_download_state(appid, {"status": "done", "success": True, "api": name,
                                    "nativeInstall": True})
        return

    _set_download_state(appid, {"status": "depot_download", "depotProgress": "Preparing..."})
    try:
        lua_path = _get_download_state(appid).get("installedPath", "")
        if not lua_path:
            steam_base = detect_steam_install_path()
            lua_path = os.path.join(steam_base or "", "config", "stplug-in", f"{appid}.lua")

        depots = _parse_lua_depots(lua_path) if os.path.exists(lua_path) else []
        if depots:
            install_dir = await _determine_install_dir(appid, fetched_name, target_library_path)
            logger.info(f"DeckTools: Starting depot download - {len(depots)} depot(s) -> {install_dir}")
            await _run_depot_download(appid, depots, install_dir)

            if _is_download_cancelled(appid):
                raise RuntimeError("cancelled")

            # Check if depot download failed
            cur_state = _get_download_state(appid)
            if cur_state.get("status") == "failed":
                return

            # Create/overwrite appmanifest so Steam recognizes the game as installed
            try:
                buildid = await _fetch_public_buildid(appid)
                await asyncio.get_running_loop().run_in_executor(
                    None, _create_or_update_appmanifest,
                    appid, install_dir, depots, fetched_name, target_library_path, buildid)
            except Exception as acf_exc:
                logger.warning(f"DeckTools: appmanifest update error: {acf_exc}")

            # If no Linux depot was available, force Proton so Steam
            # doesn't refuse to launch the Windows executable
            if not _get_download_state(appid).get("hasLinuxDepot", False):
                try:
                    from steam_utils import set_compat_tool_for_app
                    if set_compat_tool_for_app(appid):
                        logger.info(f"DeckTools: Forced proton_experimental for {appid} (Windows-only depot)")
                    else:
                        logger.warning(f"DeckTools: Could not set compat tool for {appid}")
                except Exception as proton_exc:
                    logger.warning(f"DeckTools: set_compat_tool error: {proton_exc}")

            # Re-verify SLSsteam config after all game files are in place.
            # Avoids the race condition where Steam restarts before SLSsteam
            # has processed the lua, causing the game to fail to launch.
            try:
                from slssteam_ops import reconfigure_slssteam
                await reconfigure_slssteam(appid)
                logger.info(f"DeckTools: SLSsteam config re-verified for {appid}")
            except Exception as reconf_exc:
                logger.warning(f"DeckTools: SLSsteam re-verify failed: {reconf_exc}")
        else:
            logger.info(f"DeckTools: No depots found in lua for {appid}, skipping game file download")
    except RuntimeError:
        raise
    except Exception as depot_exc:
        logger.warning(f"DeckTools: Depot download error: {depot_exc}")
        _set_download_state(appid, {"status": "failed", "error": error_code("game_download", depot_exc)})
        return

    # Save depot snapshot for update checking.
    # Use exact manifest IDs from the API response (what DDM was told to download).
    # Scanning depotcache with a numeric tiebreak is unreliable because Steam
    # manifest GIDs are content hashes, not sequential version numbers.
    try:
        from api_manifest import _depot_snapshot_path
        snap_manifests = {str(d["depot"]): str(d["manifest"]) for d in depots if d.get("manifest")}
        if snap_manifests:
            import json as _json
            snap_path = _depot_snapshot_path(appid)
            with open(snap_path, "w", encoding="utf-8") as _sf:
                _json.dump({"appid": appid, "manifests": snap_manifests}, _sf)
            logger.info(f"DeckTools: Saved depot snapshot for {appid} ({len(snap_manifests)} depots)")
    except Exception as snap_exc:
        logger.warning(f"DeckTools: depot snapshot save error: {snap_exc}")

    _set_download_state(appid, {"status": "done", "success": True, "api": name})
    return

# ---------------------------------------------------------------------------
# Main download flow (async)
# ---------------------------------------------------------------------------

async def _download_zip_for_app(appid: int, target_library_path: str = "") -> None:
    """Add a game, aggregating every enabled source before installing.

    Each source is fetched in parallel and its .lua merged with the others, so
    a game whose decryption key lives on one API and whose manifest lives on
    another still installs. Falls back to the historical first-success walk
    when the merge cannot produce something installable.
    """
    apis = load_api_manifest()
    if not apis:
        _set_download_state(appid, {"status": "failed", "error": "No APIs available"})
        return

    if not _smart_sources_enabled():
        await _download_zip_legacy(appid, target_library_path)
        return

    # A configured ACCELA/Bifrost launcher is handed the source zip itself
    # (see _process_and_install_lua). The merge has no single zip to hand
    # over, so those users keep the single-source flow.
    launcher_bin = _load_launcher_path()
    if launcher_bin and os.path.exists(launcher_bin) and not launcher_bin.endswith(".AppImage"):
        logger.info("DeckTools: external launcher configured; using single-source flow")
        await _download_zip_legacy(appid, target_library_path)
        return

    _set_download_state(appid, {
        "status": "aggregating", "currentApi": None,
        "bytesRead": 0, "totalBytes": 0, "sources": [], "contributors": [],
    })

    try:
        bundles, statuses = await _collect_sources(appid, apis)
    except Exception as exc:
        logger.warning(f"DeckTools: source aggregation failed ({exc}); falling back")
        await _download_zip_legacy(appid, target_library_path)
        return

    _set_download_state(appid, {
        "sources": statuses,
        "bytesRead": sum(s.get("bytes", 0) for s in statuses),
    })

    if _is_download_cancelled(appid):
        return

    if not bundles:
        # Nothing came back at all — the legacy walk cannot do better, and its
        # error message would be less informative than the per-source list.
        _set_download_state(appid, {"status": "failed", "error": _sources_error(statuses)})
        return

    from smart_merge import evaluate, select_preferred_items

    depots = await _fetch_depot_info(appid)
    evaluation = evaluate(appid, bundles, depots)

    if not evaluation.usable:
        logger.warning(
            f"DeckTools: merge for {appid} unusable ({evaluation.reason}); "
            f"falling back to first-success"
        )
        await _download_zip_legacy(appid, target_library_path,
                                   merge_reason=evaluation.reason)
        return

    all_manifests = [item for bundle in bundles for item in bundle.manifests]
    selected = select_preferred_items(all_manifests, evaluation.current_gids)

    logger.info(
        f"DeckTools: merged {appid} from {len(bundles)} source(s) "
        f"[{', '.join(evaluation.result.contributors)}] — "
        f"{len(evaluation.result.keys)} key(s), {len(selected)} manifest(s), "
        f"{len(evaluation.result.conflicts)} conflict(s)"
    )

    _set_download_state(appid, {
        "status": "processing",
        "contributors": list(evaluation.result.contributors),
        "conflicts": len(evaluation.result.conflicts),
    })

    try:
        loop = asyncio.get_running_loop()
        dest_file = await loop.run_in_executor(
            None, _install_merged_lua, appid, evaluation, selected
        )
        _set_download_state(appid, {"installedPath": dest_file})

        lua_text, has_linux_depot = await _enrich_lua_with_linux_depot(
            appid, read_text(dest_file)
        )
        write_text(dest_file, lua_text)
        _set_download_state(appid, {"hasLinuxDepot": has_linux_depot})
    except Exception as exc:
        logger.warning(f"DeckTools: merged install failed ({exc}); falling back")
        await _download_zip_legacy(appid, target_library_path)
        return

    if _is_download_cancelled(appid):
        return

    label = ", ".join(evaluation.result.contributors) or "merged"
    try:
        await _finalize_install(appid, target_library_path, label)
    except RuntimeError as exc:
        if str(exc) != "cancelled":
            logger.warning(f"DeckTools: merged install for {appid} failed: {exc}")
            _set_download_state(appid, {"status": "failed", "error": str(exc)})
    except Exception as exc:
        logger.warning(f"DeckTools: merged install for {appid} failed: {exc}")
        _set_download_state(appid, {"status": "failed", "error": str(exc)})


async def _download_zip_legacy(
    appid: int,
    target_library_path: str = "",
    merge_reason: str = "",
) -> None:
    """Historical first-success walk: install the first source that answers.

    Kept as the fallback for when aggregation produces nothing installable, and
    as the whole flow when the user turns smart sources off.
    """
    client = await ensure_http_client("download")
    apis = load_api_manifest()
    if not apis:
        error = f"merge_failed:{merge_reason}" if merge_reason else "No APIs available"
        _set_download_state(appid, {"status": "failed", "error": error})
        return

    dest_root = ensure_temp_download_dir()
    dest_path = os.path.join(dest_root, f"{appid}.zip")
    _set_download_state(appid, {
        "status": "checking", "currentApi": None,
        "bytesRead": 0, "totalBytes": 0, "dest": dest_path,
    })

    for api in apis:
        name = api.get("name", "Unknown")
        template = api.get("url", "")
        success_code = int(api.get("success_code", 200))
        unavailable_code = int(api.get("unavailable_code", 404))
        url = template.replace("<appid>", str(appid))

        # Hubcap (formerly Morrenus) authenticates with an "Authorization: Bearer"
        # header rather than an api_key query param. Pull the key out of the URL so
        # it can be sent as a header and never gets logged below.
        hubcap_token = ""
        if "hubcapmanifest.com" in url or "morrenus.xyz" in url:
            from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
            parts = urlsplit(url)
            remaining_qs = []
            for k, v in parse_qsl(parts.query, keep_blank_values=True):
                if k == "api_key":
                    hubcap_token = v
                else:
                    remaining_qs.append((k, v))
            url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(remaining_qs), parts.fragment))

        _set_download_state(appid, {
            "status": "checking", "currentApi": name,
            "bytesRead": 0, "totalBytes": 0,
        })
        logger.info(f"DeckTools: Trying API '{name}' -> {url}")

        try:
            headers = {"User-Agent": USER_AGENT}

            # Hubcap Bearer auth
            if hubcap_token:
                headers["Authorization"] = f"Bearer {hubcap_token}"

            # Ryuu cookie injection
            if "ryuu.lol" in url:
                ryuu = ryuu_headers()
                if ryuu:
                    headers.update(ryuu)
                else:
                    logger.warning("DeckTools: Ryuu API detected but ryuu_cookie.txt not found or empty!")

            if _is_download_cancelled(appid):
                return

            async with client.stream("GET", url, headers=headers, follow_redirects=True, timeout=30) as resp:
                code = resp.status_code
                logger.info(f"DeckTools: API '{name}' status={code}")
                if code == unavailable_code:
                    continue
                if code != success_code:
                    if "ryuu.lol" in url and code in (401, 403):
                        logger.warning(f"DeckTools: Ryuu access denied ({code}). Check if cookie expired.")
                    continue

                total = int(resp.headers.get("Content-Length", "0") or "0")
                _set_download_state(appid, {"status": "downloading", "bytesRead": 0, "totalBytes": total, "downloadStartTime": time.time()})

                with open(dest_path, "wb") as output:
                    async for chunk in resp.aiter_bytes():
                        if not chunk:
                            continue
                        if _is_download_cancelled(appid):
                            raise RuntimeError("cancelled")
                        output.write(chunk)
                        read = int(_get_download_state(appid).get("bytesRead", 0)) + len(chunk)
                        elapsed = time.time() - _get_download_state(appid).get("downloadStartTime", time.time())
                        speed = int(read / elapsed) if elapsed > 0.5 else 0
                        _set_download_state(appid, {"bytesRead": read, "speed": speed})

                if _is_download_cancelled(appid):
                    raise RuntimeError("cancelled")

                # Validate ZIP magic + Ryuu login detection
                try:
                    with open(dest_path, "rb") as fh:
                        magic = fh.read(4)
                        if magic not in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"):
                            file_size = os.path.getsize(dest_path)
                            with open(dest_path, "rb") as check_f:
                                preview = check_f.read(512)
                                content_preview = preview[:100].decode("utf-8", errors="ignore")
                            logger.warning(
                                f"DeckTools: API '{name}' returned non-zip (magic={magic.hex()}, size={file_size}, preview={content_preview[:50]})"
                            )
                            if "Login required" in content_preview or "Sign in" in content_preview:
                                logger.error("DeckTools: Ryuu site asked for login. Cookie is invalid or expired.")
                            try:
                                os.remove(dest_path)
                            except Exception:
                                pass
                            continue
                except FileNotFoundError:
                    continue

                # Process and install
                try:
                    if _is_download_cancelled(appid):
                        raise RuntimeError("cancelled")
                    _set_download_state(appid, {"status": "processing"})
                    await _process_and_install_lua(appid, dest_path)

                    if _is_download_cancelled(appid):
                        raise RuntimeError("cancelled")

                    await _finalize_install(appid, target_library_path, name)
                    return
                except Exception as install_exc:
                    if isinstance(install_exc, RuntimeError) and str(install_exc) == "cancelled":
                        try:
                            if os.path.exists(dest_path):
                                os.remove(dest_path)
                        except Exception:
                            pass
                        return
                    logger.warning(f"DeckTools: Processing failed -> {install_exc}")
                    _set_download_state(appid, {"status": "failed", "error": f"Processing failed: {install_exc}"})
                    try:
                        os.remove(dest_path)
                    except Exception:
                        pass
                    return

        except RuntimeError as cancel_exc:
            if str(cancel_exc) == "cancelled":
                try:
                    if os.path.exists(dest_path):
                        os.remove(dest_path)
                except Exception:
                    pass
                return
            _set_download_state(appid, {"status": "failed", "error": str(cancel_exc)})
            return
        except Exception as err:
            logger.warning(f"DeckTools: API '{name}' failed: {err}")
            continue

    # When we got here after an unusable merge, report why the merge failed:
    # "no base key" is actionable, "not available" is not.
    error = f"merge_failed:{merge_reason}" if merge_reason else error_code("not_available")
    _set_download_state(appid, {"status": "failed", "error": error})


async def start_download(appid: int, target_library_path: str = "") -> dict:
    try:
        appid = int(appid)
    except Exception:
        return {"success": False, "error": "Invalid appid"}

    logger.info(f"DeckTools: start_download appid={appid} library={target_library_path or '(default)'}")
    _set_download_state(appid, {"status": "queued", "bytesRead": 0, "totalBytes": 0})
    task = asyncio.create_task(_download_zip_for_app(appid, target_library_path))
    DOWNLOAD_TASKS[appid] = task
    return {"success": True}


def _fix_manifest_zip(appid: int, blob: bytes, dest_root: str) -> str:
    """A zip _process_and_install_lua can take, from a fix's manifest slot.

    lua.tools serves either a zip (lua + .manifest files) or a bare .lua named
    like ``<appid>_<fix>.lua``; a bare lua is wrapped as ``<appid>.lua``.
    """
    import zipfile
    path = os.path.join(dest_root, f"{appid}_fix_manifest.zip")
    if _looks_like_zip(blob):
        with open(path, "wb") as handle:
            handle.write(blob)
        return path
    text = blob.decode("utf-8", errors="replace")
    if "addappid" not in text.lower():
        raise ValueError("not a manifest")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{appid}.lua", text)
    return path


def _lock_fix_build(appid: int) -> None:
    """On slsteam-moon, also pin the fix's depots in ManifestPins and lock updates:
    moon locks versions there, not through the lua's setManifestid lines."""
    try:
        from runtime import detect_slssteam_flavor
        if detect_slssteam_flavor() != "slsteam-moon":
            return
        from manifest_pins import set_pin
        from paths import get_stplugin_dir
        lua = os.path.join(get_stplugin_dir() or "", f"{int(appid)}.lua")
        with open(lua, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        for depot, gid in re.findall(r'^\s*setManifestid\(\s*(\d+)\s*,\s*"(\d+)"', text, re.M):
            set_pin(appid, int(depot), gid, True)
    except Exception as exc:
        logger.warning(f"DeckTools: could not lock the fix build of {appid}: {exc}")


async def _install_fix_manifest(appid: int, fix_id: str, target_library_path: str) -> None:
    from fix_catalog import resolve_download
    label = "lua.tools Fixes"
    _set_download_state(appid, {"status": "downloading", "currentApi": label,
                                "bytesRead": 0, "totalBytes": 0})
    resolved = await resolve_download(appid, "luatools", fix_id, "manifest")
    code = resolved.get("errorCode")
    if code:
        error = error_code("source_auth", "lua.tools") if code == "authentication" \
            else error_code("fix_manifest", code)
        _set_download_state(appid, {"status": "failed", "error": error, "errorCode": code})
        return
    zip_path = ""
    try:
        client = await ensure_http_client("fix manifest")
        chunks = []
        async with client.stream("GET", resolved["url"], follow_redirects=True, timeout=60) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("Content-Length", "0") or "0")
            _set_download_state(appid, {"totalBytes": total})
            read = 0
            async for chunk in resp.aiter_bytes():
                if _is_download_cancelled(appid):
                    raise RuntimeError("cancelled")
                chunks.append(chunk)
                read += len(chunk)
                _set_download_state(appid, {"bytesRead": read})
        loop = asyncio.get_running_loop()
        zip_path = await loop.run_in_executor(
            None, _fix_manifest_zip, appid, b"".join(chunks), ensure_temp_download_dir())
        _set_download_state(appid, {"status": "processing"})
        await _process_and_install_lua(appid, zip_path, keep_pins=True)
        if _is_download_cancelled(appid):
            raise RuntimeError("cancelled")
        await loop.run_in_executor(None, _lock_fix_build, appid)
        await _finalize_install(appid, target_library_path, label)
    except Exception as exc:
        if str(exc) != "cancelled":
            logger.warning(f"DeckTools: fix manifest install failed for {appid}: {exc}")
            _set_download_state(appid, {"status": "failed", "error": error_code("fix_manifest", exc)})
    finally:
        if zip_path and os.path.exists(zip_path):
            try:
                os.remove(zip_path)
            except OSError:
                pass


async def start_fix_manifest_install(appid: int, fix_id: str, target_library_path: str = "") -> dict:
    """Add a game from the manifest a lua.tools fix ships (start + poll get_download_status)."""
    try:
        appid = int(appid)
    except Exception:
        return {"success": False, "error": "Invalid appid"}
    task = DOWNLOAD_TASKS.get(appid)
    if task and not task.done():
        return {"success": False, "error": "busy"}
    logger.info(f"DeckTools: fix manifest install appid={appid} fix={fix_id}")
    _set_download_state(appid, {"status": "queued", "bytesRead": 0, "totalBytes": 0, "error": None})
    DOWNLOAD_TASKS[appid] = asyncio.create_task(
        _install_fix_manifest(appid, str(fix_id or ""), target_library_path))
    return {"success": True}


def get_download_status(appid: int) -> dict:
    try:
        appid = int(appid)
    except Exception:
        return {"success": False, "error": "Invalid appid"}
    return {"success": True, "state": _get_download_state(appid)}


def get_active_downloads() -> dict:
    """Return all downloads that are still in progress (not terminal)."""
    active = {}
    terminal = {"done", "failed", "cancelled"}
    for appid, state in DOWNLOAD_STATE.items():
        status = state.get("status")
        if status and status not in terminal:
            active[str(appid)] = state.copy()
    return {"success": True, "downloads": active}


def cancel_download(appid: int) -> dict:
    try:
        appid = int(appid)
    except Exception:
        return {"success": False, "error": "Invalid appid"}

    state = _get_download_state(appid)
    if not state or state.get("status") in {"done", "failed"}:
        return {"success": True, "message": "Nothing to cancel"}

    _set_download_state(appid, {"status": "cancelled", "error": "Cancelled by user"})
    task = DOWNLOAD_TASKS.get(appid)
    if task and not task.done():
        task.cancel()
    return {"success": True}


def has_luatools_for_app(appid: int) -> dict:
    try:
        appid = int(appid)
    except Exception:
        return {"success": False, "error": "Invalid appid"}
    return {"success": True, "exists": has_lua_for_app(appid)}


def delete_luatools_for_app(appid: int) -> dict:
    try:
        appid = int(appid)
    except Exception:
        return {"success": False, "error": "Invalid appid"}

    base = detect_steam_install_path()
    target_dir = os.path.join(base or "", "config", "stplug-in")
    paths_to_check = [
        os.path.join(target_dir, f"{appid}.lua"),
        os.path.join(target_dir, f"{appid}.lua.disabled"),
    ]
    deleted = []
    for path in paths_to_check:
        try:
            if os.path.exists(path):
                os.remove(path)
                deleted.append(path)
        except Exception as exc:
            logger.warning(f"DeckTools: Failed to delete {path}: {exc}")
    try:
        name = _get_loaded_app_name(appid) or f"Unknown ({appid})"
        _remove_loaded_app(appid)
        if deleted:
            _log_appid_event("REMOVED", appid, name)
    except Exception:
        pass
    return {"success": True, "deleted": deleted, "count": len(deleted)}


def get_installed_lua_scripts() -> dict:
    """Get list of all installed Lua scripts from stplug-in directory."""
    try:
        _preload_app_names_cache()
        base_path = detect_steam_install_path()
        if not base_path:
            return {"success": False, "error": "Could not find Steam installation path"}

        target_dir = os.path.join(base_path, "config", "stplug-in")
        if not os.path.exists(target_dir):
            return {"success": True, "scripts": []}

        installed_scripts = []
        for filename in os.listdir(target_dir):
            if filename.endswith(".lua") or filename.endswith(".lua.disabled"):
                try:
                    appid_str = filename.replace(".lua.disabled", "").replace(".lua", "")
                    appid = int(appid_str)
                    is_disabled = filename.endswith(".lua.disabled")

                    game_name = APP_NAME_CACHE.get(appid, "")
                    if not game_name:
                        game_name = _get_loaded_app_name(appid)
                    if not game_name:
                        game_name = f"Unknown Game ({appid})"

                    file_path = os.path.join(target_dir, filename)
                    file_stat = os.stat(file_path)

                    import datetime
                    modified_time = datetime.datetime.fromtimestamp(file_stat.st_mtime)

                    installed_scripts.append({
                        "appid": appid,
                        "gameName": game_name,
                        "filename": filename,
                        "isDisabled": is_disabled,
                        "fileSize": file_stat.st_size,
                        "modifiedDate": modified_time.strftime("%Y-%m-%d %H:%M:%S"),
                        "path": file_path,
                        "hasGameFiles": os.path.exists(
                            os.path.join(base_path, "steamapps", f"appmanifest_{appid}.acf")
                        ),
                    })
                except ValueError:
                    continue
                except Exception:
                    continue

        installed_scripts.sort(key=lambda x: x["appid"])
        return {"success": True, "scripts": installed_scripts}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def read_loaded_apps() -> dict:
    try:
        path = _loaded_apps_path()
        entries = []
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as handle:
                for line in handle.read().splitlines():
                    if ":" in line:
                        appid_str, name = line.split(":", 1)
                        appid_str = appid_str.strip()
                        name = name.strip()
                        if appid_str.isdigit() and name:
                            entries.append({"appid": int(appid_str), "name": name})
        return {"success": True, "apps": entries}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def dismiss_loaded_apps() -> dict:
    """Delete the loadedappids.txt file."""
    try:
        path = _loaded_apps_path()
        if os.path.exists(path):
            os.remove(path)
        return {"success": True}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def save_launcher_path_config(path: str) -> dict:
    try:
        path_file = data_path("launcher_path.txt")
        clean_path = path.strip()
        with open(path_file, "w", encoding="utf-8") as f:
            f.write(clean_path)
        return {"success": True, "path": clean_path}
    except Exception as e:
        return {"success": False, "error": str(e)}


def load_launcher_path() -> str:
    """Public accessor for the launcher path."""
    return _load_launcher_path()
