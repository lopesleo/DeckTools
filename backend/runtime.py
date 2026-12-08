"""Which SLSsteam runtime is installed, and which download engine to use.

Two runtimes exist:

* **enter-the-wired** (``AceSLS/SLSsteam``) — what the plugin installs today.
  Steam only *launches* games through it; content comes from
  DepotDownloaderMod (DDM).
* **slsteam-moon** (``swwayps/slsteam-moon``) — injects through a wrapper at
  ``~/.local/share/SLSsteam/path/steam`` and lets the Steam client itself
  download a provisioned app: it reads the same ``config/stplug-in/<appid>.lua``
  and ``depotcache/<depot>_<gid>.manifest`` files the plugin already writes.

Detection is file-only (no network).  The "steam" engine is opt-in and only
offered on slsteam-moon: whether Steam really shows **Install** for an app the
account does not own is the open question of phase C0, to be answered on a
real Deck.  The default stays DDM, so nothing changes for anyone who does not
flip the setting.
"""

from __future__ import annotations

import os
from typing import Dict

from paths import data_path, user_path
from utils import read_text, write_text

ENGINES = ("ddm", "steam")
_ENGINE_FILE = "download_engine.txt"

MOON_WRAPPER_MARK = "slsteam-moon wrapper"
MOON_DESKTOP_TAG = "X-SLSteamMoon-Patched=true"


def classify_flavor(wrapper_text: str, desktop_text: str, has_sls_library: bool) -> str:
    """"slsteam-moon" | "enter-the-wired" | "none" from what is on disk (pure)."""
    if MOON_WRAPPER_MARK in (wrapper_text or "") or MOON_DESKTOP_TAG in (desktop_text or ""):
        return "slsteam-moon"
    if has_sls_library:
        return "enter-the-wired"
    return "none"


def _read(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read(65536)
    except OSError:
        return ""


def detect_slssteam_flavor() -> str:
    sls_dir = user_path(".local/share/SLSsteam")
    wrapper = _read(os.path.join(sls_dir, "path", "steam"))
    desktop = _read(user_path(".local/share/applications/steam.desktop"))
    has_lib = os.path.isfile(os.path.join(sls_dir, "SLSsteam.so"))
    return classify_flavor(wrapper, desktop, has_lib)


def classify_flatpak_steam(launcher_text: str, has_flatpak_data: bool) -> bool:
    """True when Steam runs as a Flatpak (pure).

    slsteam-moon injects through a host-side wrapper that a Flatpak Steam never
    calls (Anatase's Game Mode runs ``flatpak run org.anatase.Steam`` directly),
    so installing it there would look fine and inject nothing.
    """
    return "flatpak run" in (launcher_text or "") or has_flatpak_data


def steam_is_flatpak() -> bool:
    launcher = _read("/usr/bin/steam")
    var_app = user_path(".var/app")
    try:
        has_data = any(name.endswith(".Steam") for name in os.listdir(var_app))
    except OSError:
        has_data = False
    return classify_flatpak_steam(launcher, has_data)


def resolve_engine(setting: str, flavor: str) -> str:
    """The engine a download really uses: "steam" only when chosen *and* possible."""
    return "steam" if setting == "steam" and flavor == "slsteam-moon" else "ddm"


def get_engine_setting() -> str:
    value = read_text(data_path(_ENGINE_FILE)).strip().lower()
    return value if value in ENGINES else "ddm"


def set_engine_setting(engine: str) -> Dict:
    engine = str(engine or "").strip().lower()
    if engine not in ENGINES:
        return {"success": False, "error": "invalid_engine"}
    if engine == "steam" and detect_slssteam_flavor() != "slsteam-moon":
        return {"success": False, "error": "needs_slsteam_moon"}
    try:
        write_text(data_path(_ENGINE_FILE), engine)
    except Exception as exc:
        return {"success": False, "error": str(exc)}
    return {"success": True, "engine": engine}


def current_engine() -> str:
    return resolve_engine(get_engine_setting(), detect_slssteam_flavor())


def get_runtime_info() -> Dict:
    flavor = detect_slssteam_flavor()
    setting = get_engine_setting()
    return {
        "success": True,
        "flavor": flavor,
        "supportsNativeDownload": flavor == "slsteam-moon",
        "steamFlatpak": steam_is_flatpak(),
        "engineSetting": setting,
        "engine": resolve_engine(setting, flavor),
    }


# ---------------------------------------------------------------------------
# Native install progress (engine "steam"): Steam's own appmanifest
# ---------------------------------------------------------------------------

def acf_progress(acf_text: str) -> Dict:
    """StateFlags / BytesDownloaded / BytesToDownload from an appmanifest (pure)."""
    import re

    def number(key: str) -> int:
        match = re.search(r'"' + key + r'"\s+"(\d+)"', acf_text or "", re.IGNORECASE)
        return int(match.group(1)) if match else 0

    flags = number("StateFlags")
    done = number("BytesDownloaded")
    total = number("BytesToDownload")
    return {
        "found": bool(acf_text),
        "stateFlags": flags,
        "bytesDownloaded": done,
        "bytesToDownload": total,
        # 4 = fully installed; 1024 = update running; 2 = update required.
        "installed": bool(flags & 4) and not (flags & (2 | 1024)),
        "percent": round(done * 100 / total, 1) if total else 0.0,
    }


def native_install_progress(appid: int) -> Dict:
    """Steam's own progress for an app it is installing (engine "steam")."""
    from steam_utils import get_steam_libraries
    for library in get_steam_libraries():
        path = os.path.join(library.get("path", ""), "steamapps", f"appmanifest_{int(appid)}.acf")
        if os.path.isfile(path):
            return {"success": True, **acf_progress(_read(path))}
    return {"success": True, **acf_progress("")}
