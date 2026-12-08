"""Install slsteam-moon, or switch an enter-the-wired install to it.

DeckTools needs slsteam-moon.  The release is downloaded and checked against
its ``.sha256``, ``~/.local/share/SLSsteam`` and ``config.yaml`` are backed
up, the old LD_AUDIT line in ``/usr/bin/steam``/``steam.sh`` is removed (two
auditors abort Steam; the files are saved first), and then:

* **host Steam** — moon's own ``setup.sh install`` runs as the desktop user,
  without sudo (wrapper, desktop entries, SteamOS Game Mode drop-in);
* **Flatpak Steam** — the release's ``bin/`` is copied into
  ``~/.local/share/SLSsteam``, the Flatpak override gets ``LD_AUDIT`` and
  ``pattern-refresh`` runs (``flatpak_runtime``).  A build that accepts the
  Flatpak container is never replaced by one that does not.

The user's ``config.yaml`` is put back and the runtime must be detected
afterwards; anything failing after the first change rolls everything back.
A host Steam needs a Steam restart; a Flatpak one needs Game Mode to be left
and entered again, so the sandbox starts with the new override.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import zipfile
from typing import Any, Dict, Optional

from http_client import ensure_http_client
from paths import data_path, find_slssteam_root, get_slssteam_config_path, user_name, user_owner, user_path

try:
    import decky  # type: ignore
    logger = decky.logger
except ImportError:
    import logging
    logger = logging.getLogger("decktools")

RELEASE_API = "https://api.github.com/repos/swwayps/slsteam-moon/releases/latest"
_ASSET_RE = re.compile(r"^slsteam-moon-linux-[\w.\-]+\.zip$")
_STATE_FILE = "runtime_migration.json"
_SETUP_TIMEOUT = 600

MIGRATION_STATE: Dict[str, Any] = {"status": "idle"}


def _set(**update) -> None:
    MIGRATION_STATE.update(update)
    if update.get("status"):
        logger.info(f"DeckTools: runtime migration -> {update['status']}")


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def pick_assets(release: Any) -> Optional[Dict[str, str]]:
    """{"tag", "zip", "sha256"} download URLs from a GitHub release payload."""
    if not isinstance(release, dict):
        return None
    zip_url = sha_url = ""
    for asset in release.get("assets") or []:
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if not url.startswith("https://github.com/swwayps/slsteam-moon/releases/download/"):
            continue
        if _ASSET_RE.match(name):
            zip_url = url
        elif _ASSET_RE.match(name[:-len(".sha256")] if name.endswith(".sha256") else ""):
            sha_url = url
    if not zip_url or not sha_url:
        return None
    return {"tag": str(release.get("tag_name") or ""), "zip": zip_url, "sha256": sha_url}


def expected_sha256(text: str) -> str:
    match = re.search(r"\b([0-9a-fA-F]{64})\b", text or "")
    return match.group(1).lower() if match else ""


def safe_members(names) -> bool:
    for name in names:
        clean = name.replace("\\", "/")
        if clean.startswith("/") or re.match(r"^[A-Za-z]:", clean) or ".." in clean.split("/"):
            return False
    return True


# ---------------------------------------------------------------------------
# State on disk
# ---------------------------------------------------------------------------

def _load_state() -> Dict[str, Any]:
    try:
        with open(data_path(_STATE_FILE), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_state(state: Dict[str, Any]) -> None:
    path = data_path(_STATE_FILE)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(state, fh)
    os.replace(path + ".tmp", path)


def _work_dir() -> str:
    return user_path(".cache/decktools/slsteam-moon")


def _backup_dir() -> str:
    return os.path.join(os.path.dirname(data_path(_STATE_FILE)), "runtime_backup")


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------

def _chown_tree(path: str) -> None:
    subprocess.run(["chown", "-R", user_owner(), path], capture_output=True)


def _run_setup(work: str, command: str) -> int:
    """Run setup.sh as the desktop user, logging its output."""
    import pwd
    name = user_name()
    entry = pwd.getpwnam(name)
    runtime_dir = f"/run/user/{entry.pw_uid}"
    env = {
        "HOME": entry.pw_dir,
        "USER": name,
        "LOGNAME": name,
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "XDG_RUNTIME_DIR": runtime_dir,
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime_dir}/bus",
        # Never block on a password prompt from inside Game Mode.
        "SLSM_SUDO_DENIED": "1",
        "SUDO_ASKPASS": "/bin/false",
    }
    log_path = os.path.join(os.path.dirname(data_path(_STATE_FILE)), "logs", "runtime_migration.log")
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as log:
        log.write(f"\n=== {time.strftime('%F %T')} setup.sh {command}\n")
        log.flush()
        proc = subprocess.run(
            ["runuser", "-u", name, "--", "bash", "setup.sh", command],
            cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            timeout=_SETUP_TIMEOUT,
        )
    return proc.returncode


def _backup(state: Dict[str, Any]) -> None:
    backup = _backup_dir()
    shutil.rmtree(backup, ignore_errors=True)
    os.makedirs(backup)
    sls_dir = find_slssteam_root()
    if os.path.isdir(sls_dir):
        shutil.copytree(sls_dir, os.path.join(backup, "SLSsteam"), symlinks=True)
        state["slsDir"] = sls_dir
    config = get_slssteam_config_path()
    if os.path.isfile(config):
        shutil.copy2(config, os.path.join(backup, "config.yaml"))
        state["configPath"] = config


def _restore(state: Dict[str, Any]) -> None:
    backup = _backup_dir()
    sls_dir = state.get("slsDir") or find_slssteam_root()
    saved = os.path.join(backup, "SLSsteam")
    if os.path.isdir(saved):
        shutil.rmtree(sls_dir, ignore_errors=True)
        shutil.copytree(saved, sls_dir, symlinks=True)
        _chown_tree(sls_dir)
    _restore_config(state)


def _restore_config(state: Dict[str, Any]) -> None:
    saved = os.path.join(_backup_dir(), "config.yaml")
    target = state.get("configPath") or get_slssteam_config_path()
    if os.path.isfile(saved):
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copy2(saved, target)
        subprocess.run(["chown", user_owner(), target], capture_output=True)


def _extract(zip_path: str, work: str) -> None:
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    with zipfile.ZipFile(zip_path) as archive:
        if not safe_members(archive.namelist()):
            raise ValueError("unsafe_archive")
        archive.extractall(work)
    # The release zip may wrap everything in one top-level folder.
    if not os.path.isfile(os.path.join(work, "setup.sh")):
        entries = os.listdir(work)
        if len(entries) == 1 and os.path.isfile(os.path.join(work, entries[0], "setup.sh")):
            inner = os.path.join(work, entries[0])
            for name in os.listdir(inner):
                shutil.move(os.path.join(inner, name), os.path.join(work, name))
            os.rmdir(inner)
    if not os.path.isfile(os.path.join(work, "setup.sh")):
        raise ValueError("no_setup_script")
    _chown_tree(work)


async def _download(assets: Dict[str, str], dest: str) -> None:
    client = await ensure_http_client("slsteam-moon")
    sha = await client.get(assets["sha256"], timeout=30)
    if sha.status_code != 200:
        raise RuntimeError(f"sha256 HTTP {sha.status_code}")
    expected = expected_sha256(sha.text)
    if not expected:
        raise RuntimeError("bad_checksum_file")
    digest = hashlib.sha256()
    async with client.stream("GET", assets["zip"], timeout=60) as resp:
        resp.raise_for_status()
        with open(dest, "wb") as out:
            async for chunk in resp.aiter_bytes():
                digest.update(chunk)
                out.write(chunk)
    if digest.hexdigest() != expected:
        os.remove(dest)
        raise RuntimeError("checksum_mismatch")


# ---------------------------------------------------------------------------
# Flows
# ---------------------------------------------------------------------------

async def _migrate() -> None:
    from paths import remove_slssteam_injection
    from runtime import detect_slssteam_flavor, steam_is_flatpak
    loop = asyncio.get_running_loop()
    state: Dict[str, Any] = {"migrated": False}
    touched = False
    try:
        _set(status="downloading", error=None)
        client = await ensure_http_client("slsteam-moon")
        release = await client.get(RELEASE_API, timeout=20,
                                   headers={"Accept": "application/vnd.github+json"})
        assets = pick_assets(release.json() if release.status_code == 200 else None)
        if not assets:
            raise RuntimeError("release_not_found")
        zip_path = data_path("slsteam-moon.zip")
        await _download(assets, zip_path)
        state["tag"] = assets["tag"]

        _set(status="preparing")
        work = _work_dir()
        await loop.run_in_executor(None, _extract, zip_path, work)
        await loop.run_in_executor(None, _backup, state)

        _set(status="installing")
        await loop.run_in_executor(None, _save_launch_files, state)
        touched = True
        removed = await loop.run_in_executor(None, remove_slssteam_injection)
        if not removed.get("success"):
            raise RuntimeError("could_not_remove_injection")
        flatpak = steam_is_flatpak()
        build = {"flatpak": True}
        if flatpak:
            build = await loop.run_in_executor(None, _install_flatpak, work, state)
        else:
            code = await loop.run_in_executor(None, _run_setup, work, "install")
            if code != 0:
                raise RuntimeError(f"setup_failed:{code}")
        await loop.run_in_executor(None, _restore_config, state)
        if detect_slssteam_flavor() != "slsteam-moon":
            raise RuntimeError("not_detected_after_install")

        state.update({"migrated": True, "at": time.time(), "workDir": work})
        await loop.run_in_executor(None, _save_state, state)
        # Flatpak: the sandbox only picks the override up on a fresh start.
        _set(status="done", tag=assets["tag"], flatpak=flatpak,
             buildSupportsFlatpak=bool(build.get("flatpak")))
    except Exception as exc:
        logger.warning(f"DeckTools: runtime migration failed: {exc}")
        if touched:
            _set(status="rolling_back")
            try:
                await loop.run_in_executor(None, _rollback_after_failure, state)
            except Exception as rb_exc:
                logger.error(f"DeckTools: rollback failed: {rb_exc}")
                _set(status="failed", error=f"rollback_failed:{exc}")
                return
        _set(status="failed", error=str(exc))


def _save_launch_files(state: Dict[str, Any]) -> None:
    """Keep the launch scripts that carry our old LD_AUDIT line, verbatim."""
    from paths import _STEAM_PATHS, _USR_BIN_STEAM
    saved = {}
    for target in [_USR_BIN_STEAM] + [os.path.join(c, "steam.sh") for c in _STEAM_PATHS]:
        try:
            with open(target, "r", encoding="utf-8") as fh:
                content = fh.read()
        except OSError:
            continue
        if "LD_AUDIT=" in content and "SLSsteam.so" in content:
            saved[target] = content
    state["launchFiles"] = saved


def _restore_launch_files(state: Dict[str, Any]) -> None:
    from paths import _USR_BIN_STEAM
    for target, content in (state.get("launchFiles") or {}).items():
        readonly = target == _USR_BIN_STEAM
        if readonly:
            subprocess.run(["steamos-readonly", "disable"], capture_output=True)
        try:
            mode = os.stat(target).st_mode if os.path.exists(target) else 0o755
            with open(target + ".tmp", "w", encoding="utf-8") as fh:
                fh.write(content)
            os.chmod(target + ".tmp", mode)
            os.replace(target + ".tmp", target)
        except OSError as exc:
            logger.warning(f"DeckTools: could not restore {target}: {exc}")
        finally:
            if readonly:
                subprocess.run(["steamos-readonly", "enable"], capture_output=True)


def _rollback_after_failure(state: Dict[str, Any]) -> None:
    work = _work_dir()
    if state.get("mode") == "flatpak":
        import flatpak_runtime
        if not state.get("hadAudit") and state.get("appId"):
            flatpak_runtime.clear_audit(state["appId"])
    elif os.path.isfile(os.path.join(work, "setup.sh")):
        try:
            _run_setup(work, "uninstall")
        except Exception as exc:
            logger.warning(f"DeckTools: setup.sh uninstall during rollback: {exc}")
    _restore(state)
    _restore_launch_files(state)


def _install_flatpak(work: str, state: Dict[str, Any]) -> Dict[str, bool]:
    """Copy the release's bin/ next to the override target and set LD_AUDIT."""
    import flatpak_runtime
    from paths import find_steam_root
    app_id = flatpak_runtime.find_app_id()
    state.update({"mode": "flatpak", "appId": app_id,
                  "hadAudit": flatpak_runtime.audit_active(app_id)})
    sls_dir = user_path(".local/share/SLSsteam")
    os.makedirs(sls_dir, exist_ok=True)
    current = flatpak_runtime.scan_library(os.path.join(sls_dir, "SLSsteam.so"))
    incoming = flatpak_runtime.scan_library(os.path.join(work, "bin", "SLSsteam.so"))
    keep_library = current["flatpak"] and not incoming["flatpak"]
    if keep_library:
        logger.info("DeckTools: keeping the installed SLSsteam.so: the release build does not load in Flatpak")
    for name in os.listdir(os.path.join(work, "bin")):
        if keep_library and name == "SLSsteam.so":
            continue
        shutil.copy2(os.path.join(work, "bin", name), os.path.join(sls_dir, name))
    _chown_tree(sls_dir)
    flatpak_runtime.set_audit(app_id)
    flatpak_runtime.refresh_patterns(find_steam_root() or "", flatpak_runtime.config_root(app_id))
    return flatpak_runtime.scan_library(os.path.join(sls_dir, "SLSsteam.so"))


def _busy() -> bool:
    return MIGRATION_STATE.get("status") in ("downloading", "preparing", "installing", "rolling_back")


async def start_migration() -> Dict:
    from runtime import detect_slssteam_flavor
    if _busy():
        return {"success": False, "error": "busy"}
    if detect_slssteam_flavor() == "slsteam-moon":
        return {"success": False, "error": "already_slsteam_moon"}
    _set(status="queued", error=None)
    asyncio.create_task(_migrate())
    return {"success": True}


def get_status() -> Dict:
    state = _load_state()
    return {"success": True, "state": dict(MIGRATION_STATE),
            "migrated": bool(state.get("migrated")), "tag": state.get("tag", "")}


async def refresh_patterns() -> Dict:
    """Run pattern-refresh for a Flatpak Steam (moon's wrapper does it on a host one)."""
    import flatpak_runtime
    from paths import find_steam_root
    app_id = flatpak_runtime.find_app_id()
    if not (app_id and flatpak_runtime.audit_active(app_id)):
        return {"success": False, "error": "not_flatpak_moon"}
    ok = await asyncio.get_running_loop().run_in_executor(
        None, flatpak_runtime.refresh_patterns, find_steam_root() or "", flatpak_runtime.config_root(app_id))
    return {"success": ok}
