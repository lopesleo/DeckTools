"""slsteam-moon under a Flatpak Steam (Anatase's ``org.anatase.Steam``, Flathub).

slsteam-moon normally injects through a host wrapper script, which a Flatpak
Steam never runs.  The Flatpak equivalent is a per-user override that hands
the sandbox ``LD_AUDIT``::

    ~/.local/share/flatpak/overrides/<app-id>
    [Environment]
    LD_AUDIT=/home/<user>/.local/share/SLSsteam/SLSsteam.so

Rules learned on a real Anatase install:

* Only ``LD_AUDIT`` goes in.  Forcing ``container=pressure-vessel`` there
  black-screens Game Mode.
* The library itself must accept ``container=flatpak`` with
  ``PRESSURE_VESSEL_RUNTIME`` set; upstream's gate only knows
  ``pressure-vessel``.  ``build_supports_flatpak`` tells the two builds apart,
  and a build that does is never replaced by one that does not.
* A new override only reaches Steam once the Flatpak instance restarts:
  leaving and re-entering Game Mode, not Steam's own restart.
* Without the wrapper nothing refreshes the hook patterns after a Steam update,
  so the plugin runs ``pattern-refresh`` itself.
"""

from __future__ import annotations

import os
import re
import subprocess
from typing import Dict, List, Optional

from paths import user_name, user_owner, user_path

try:
    import decky  # type: ignore
    logger = decky.logger
except ImportError:
    import logging
    logger = logging.getLogger("decktools")

KNOWN_APP_IDS = ("org.anatase.Steam", "com.valvesoftware.Steam")
FLATPAK_MARK = b"PRESSURE_VESSEL_RUNTIME"
MOON_MARK = b"slsteam-moon"
_LAUNCHERS = ("/usr/bin/steam", "/usr/local/bin/steam")


# ---------------------------------------------------------------------------
# Pure
# ---------------------------------------------------------------------------

def app_id_from_launcher(text: str) -> str:
    """The app id a ``flatpak run <id>`` launcher script starts, or ""."""
    match = re.search(r"flatpak\s+run\s+(?:--\S+\s+)*([A-Za-z0-9_.-]+\.[A-Za-z0-9_-]+)", text or "")
    return match.group(1) if match else ""


def pick_app_id(launcher_text: str, var_app_dirs: List[str]) -> str:
    found = app_id_from_launcher(launcher_text)
    if found:
        return found
    for known in KNOWN_APP_IDS:
        if known in var_app_dirs:
            return known
    for name in var_app_dirs:
        if name.endswith(".Steam"):
            return name
    return ""


def _sections(text: str) -> List[List[str]]:
    """``[[header, line, ...], ...]``; lines before any header go under ""."""
    sections: List[List[str]] = [[""]]
    for line in (text or "").splitlines():
        if line.strip().startswith("[") and line.strip().endswith("]"):
            sections.append([line.strip()])
        else:
            sections[-1].append(line)
    return sections


def _join(sections: List[List[str]]) -> str:
    out: List[str] = []
    for section in sections:
        header, body = section[0], [l for l in section[1:]]
        while body and not body[-1].strip():
            body.pop()
        if not header and not body:
            continue
        if out:
            out.append("")
        if header:
            out.append(header)
        out.extend(body)
    return "\n".join(out) + "\n" if out else ""


def audit_in_override(text: str) -> str:
    """The LD_AUDIT an override sets, or ""."""
    for section in _sections(text):
        if section[0] == "[Environment]":
            for line in section[1:]:
                key, _, value = line.partition("=")
                if key.strip() == "LD_AUDIT":
                    return value.strip()
    return ""


def override_with_audit(text: str, library: str) -> str:
    """The override with LD_AUDIT set to ``library``; everything else kept."""
    sections = _sections(text)
    env = next((s for s in sections if s[0] == "[Environment]"), None)
    if env is None:
        env = ["[Environment]"]
        sections.append(env)
    env[1:] = [l for l in env[1:] if l.partition("=")[0].strip() != "LD_AUDIT"]
    env.append(f"LD_AUDIT={library}")
    return _join(sections)


def override_without_audit(text: str) -> str:
    sections = _sections(text)
    for section in sections:
        if section[0] == "[Environment]":
            section[1:] = [l for l in section[1:] if l.partition("=")[0].strip() != "LD_AUDIT"]
    sections = [s for s in sections if s[0] != "[Environment]" or any(l.strip() for l in s[1:])]
    return _join(sections)


def build_supports_flatpak(blob: bytes) -> bool:
    return FLATPAK_MARK in (blob or b"")


def build_is_moon(blob: bytes) -> bool:
    return MOON_MARK in (blob or b"")


# ---------------------------------------------------------------------------
# I/O
# ---------------------------------------------------------------------------

def _read(path: str, limit: int = 65536) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read(limit)
    except OSError:
        return ""


def library_path() -> str:
    return user_path(".local/share/SLSsteam/SLSsteam.so")


def _scan_library(path: str) -> Dict[str, bool]:
    """Look for the build markers without loading 24 MB at once."""
    found = {"moon": False, "flatpak": False}
    tail = b""
    try:
        with open(path, "rb") as handle:
            while True:
                block = handle.read(1 << 20)
                if not block:
                    break
                window = tail + block
                found["moon"] = found["moon"] or build_is_moon(window)
                found["flatpak"] = found["flatpak"] or build_supports_flatpak(window)
                if all(found.values()):
                    break
                tail = window[-64:]
    except OSError:
        pass
    return found


def scan_library(path: Optional[str] = None) -> Dict[str, bool]:
    return _scan_library(path or library_path())


def find_app_id() -> str:
    launcher = next((t for t in (_read(p) for p in _LAUNCHERS) if "flatpak" in t), "")
    try:
        dirs = os.listdir(user_path(".var/app"))
    except OSError:
        dirs = []
    return pick_app_id(launcher, dirs)


def is_flatpak_steam() -> bool:
    return bool(find_app_id())


def override_path(app_id: str) -> str:
    return user_path(f".local/share/flatpak/overrides/{app_id}")


def audit_active(app_id: Optional[str] = None) -> bool:
    """The override hands the sandbox our SLSsteam.so, and the file is there."""
    app_id = app_id or find_app_id()
    if not app_id:
        return False
    audit = audit_in_override(_read(override_path(app_id)))
    return bool(audit) and audit == library_path() and os.path.isfile(audit)


def _write_override(app_id: str, text: str) -> None:
    path = override_path(app_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not text.strip():
        try:
            os.remove(path)
        except OSError:
            pass
        return
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    subprocess.run(["chown", user_owner(), path], capture_output=True)


def set_audit(app_id: str) -> None:
    _write_override(app_id, override_with_audit(_read(override_path(app_id)), library_path()))


def clear_audit(app_id: str) -> None:
    _write_override(app_id, override_without_audit(_read(override_path(app_id))))


def config_root(app_id: str) -> str:
    """Where SLSsteam inside the sandbox looks for ``SLSsteam/config.yaml``.

    A sandbox with its own XDG_CONFIG_HOME (Flathub) keeps it in
    ``~/.var/app/<id>/config``; one that shares the host's (Anatase) uses
    ``~/.config``.  Whichever already holds a SLSsteam folder wins.
    """
    sandboxed = user_path(f".var/app/{app_id}/config")
    if os.path.isdir(os.path.join(sandboxed, "SLSsteam")):
        return sandboxed
    return user_path(".config")


def refresh_patterns(steam_root: str, cfg_root: str, timeout: int = 180) -> bool:
    """Run slsteam-moon's pattern-refresh as the desktop user."""
    helper = user_path(".local/share/SLSsteam/pattern-refresh")
    if not (os.path.isfile(helper) and steam_root):
        return False
    env = {"HOME": user_path(""), "PATH": "/usr/local/bin:/usr/bin:/bin"}
    try:
        proc = subprocess.run(
            ["runuser", "-u", user_name(), "--", helper, "--steam-root", steam_root,
             "--config-root", cfg_root],
            env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
        )
        if proc.returncode != 0:
            logger.warning(f"DeckTools: pattern-refresh exited {proc.returncode}: "
                           f"{proc.stderr.decode(errors='replace')[-300:]}")
        return proc.returncode == 0
    except Exception as exc:
        logger.warning(f"DeckTools: pattern-refresh failed: {exc}")
        return False


def status() -> Dict:
    app_id = find_app_id()
    if not app_id:
        return {"flatpak": False}
    build = scan_library()
    return {
        "flatpak": True,
        "appId": app_id,
        "auditSet": audit_active(app_id),
        "buildSupportsFlatpak": build["flatpak"],
        "buildIsMoon": build["moon"],
    }
