"""Which SLSsteam runtime is installed.

DeckTools 1.0 needs **slsteam-moon** (``swwayps/slsteam-moon``): with the
plugin's ``config/stplug-in/<appid>.lua`` and ``depotcache`` manifests in
place, the Steam client itself downloads, updates and launches the game.

It is found in one of two ways:

* a host Steam: moon's wrapper at ``~/.local/share/SLSsteam/path/steam`` or
  its tag in the patched ``steam.desktop``;
* a Flatpak Steam: a user override handing the sandbox ``LD_AUDIT`` with a
  moon build of ``SLSsteam.so`` (see ``flatpak_runtime``).

Anything else with a ``SLSsteam.so`` is the old **enter-the-wired** runtime,
which cannot download on its own any more; the UI offers the switch.
Detection is file-only (no network).
"""

from __future__ import annotations

import os
from typing import Dict

from paths import user_path

MOON_WRAPPER_MARK = "slsteam-moon wrapper"
MOON_DESKTOP_TAG = "X-SLSteamMoon-Patched=true"


def classify_flavor(wrapper_text: str, desktop_text: str, has_sls_library: bool,
                    flatpak_moon: bool = False) -> str:
    """"slsteam-moon" | "enter-the-wired" | "none" from what is on disk (pure)."""
    if flatpak_moon:
        return "slsteam-moon"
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
    import flatpak_runtime
    sls_dir = user_path(".local/share/SLSsteam")
    wrapper = _read(os.path.join(sls_dir, "path", "steam"))
    desktop = _read(user_path(".local/share/applications/steam.desktop"))
    has_lib = os.path.isfile(os.path.join(sls_dir, "SLSsteam.so"))
    flatpak_moon = False
    if has_lib and flatpak_runtime.audit_active():
        flatpak_moon = flatpak_runtime.scan_library()["moon"]
    return classify_flavor(wrapper, desktop, has_lib, flatpak_moon)


def steam_is_flatpak() -> bool:
    import flatpak_runtime
    return flatpak_runtime.is_flatpak_steam()


def get_runtime_info() -> Dict:
    import flatpak_runtime
    flavor = detect_slssteam_flavor()
    flatpak = flatpak_runtime.status()
    # On a Flatpak Steam the build must also accept the Flatpak container,
    # or the override loads it and it unloads itself straight away.
    ready = flavor == "slsteam-moon" and (not flatpak["flatpak"] or flatpak["buildSupportsFlatpak"])
    return {
        "success": True,
        "flavor": flavor,
        "ready": ready,
        "steamFlatpak": flatpak["flatpak"],
        "flatpak": flatpak,
    }


# ---------------------------------------------------------------------------
# Native install progress: Steam's own appmanifest
# ---------------------------------------------------------------------------

def get_moon_steamless(appid: int, account_id: int) -> Dict:
    """Use the Moon kit installed by setup.sh and read the active user's options."""
    from paths import find_steam_root
    from proton import launch_options_for_app

    appid, account_id = int(appid), int(account_id)
    steam_root = find_steam_root()
    if not steam_root or appid <= 0 or account_id <= 0:
        return {"success": False}
    moon_root = user_path(".local/share/SLSsteam")
    ready = (
        detect_slssteam_flavor() == "slsteam-moon"
        and os.access(os.path.join(moon_root, "steamstub-bypass", "run-steamless.sh"), os.X_OK)
        and os.path.isfile(os.path.join(moon_root, "steamless-bin", "Steamless.CLI.exe"))
    )
    config = os.path.join(steam_root, "userdata", str(account_id), "config", "localconfig.vdf")
    if not os.path.isfile(config):
        return {"success": False}
    return {"success": True, "ready": ready, "launchOptions": launch_options_for_app(_read(config), appid)}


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
    """Steam's own progress for an app it is installing."""
    from steam_utils import get_steam_libraries
    for library in get_steam_libraries():
        path = os.path.join(library.get("path", ""), "steamapps", f"appmanifest_{int(appid)}.acf")
        if os.path.isfile(path):
            return {"success": True, **acf_progress(_read(path))}
    return {"success": True, **acf_progress("")}
