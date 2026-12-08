"""
Platform detection and path resolution for DeckTools (Linux/SteamOS).

Centralises all platform-specific logic. Decky runs as root, so ``~`` expands
to /root/. The desktop user Steam runs as is resolved once by
:func:`user_name` / :func:`user_home` — "deck" on a Steam Deck, but anything
on Bazzite, a ROG Ally or another distro. Never hardcode /home/deck.
"""

from __future__ import annotations

import functools
import os
from typing import Optional, Tuple

try:
    import decky  # type: ignore
    _DECKY_AVAILABLE = True
except ImportError:
    _DECKY_AVAILABLE = False


# ---------------------------------------------------------------------------
# Desktop user (the one Steam runs as)
# ---------------------------------------------------------------------------

_FALLBACK_USER = "deck"


def _usable_user(name: Optional[str]) -> bool:
    return bool(name) and name != "root"


def _home_of(name: str) -> Optional[str]:
    try:
        import pwd
        return pwd.getpwnam(name).pw_dir
    except Exception:
        return None


def _user_with_steam() -> Optional[Tuple[str, str]]:
    """First regular account whose home holds a Steam install."""
    try:
        import pwd
        accounts = sorted(pwd.getpwall(), key=lambda entry: entry.pw_uid)
    except Exception:
        return None
    for entry in accounts:
        # Regular accounts only (1000..59999; 65534 is nobody). Filter by uid,
        # not by path: Bazzite and other atomic distros use /var/home/<user>.
        if not 1000 <= entry.pw_uid < 60000:
            continue
        for rel in (".local/share/Steam", ".steam/steam"):
            if os.path.isdir(os.path.join(entry.pw_dir, rel)):
                return entry.pw_name, entry.pw_dir
    return None


@functools.lru_cache(maxsize=1)
def _resolve_user() -> Tuple[str, str]:
    """(username, home) of the desktop user, resolved once per process.

    Order: what Decky tells us, then sudo, then whoever owns a Steam install,
    and only then the Steam Deck default.
    """
    candidates = []
    if _DECKY_AVAILABLE:
        candidates.append((getattr(decky, "DECKY_USER", ""),
                           getattr(decky, "DECKY_USER_HOME", "")))
    candidates.append((os.environ.get("DECKY_USER", ""),
                       os.environ.get("DECKY_USER_HOME", "")))
    candidates.append((os.environ.get("SUDO_USER", ""), ""))

    for name, home in candidates:
        if not _usable_user(name):
            continue
        home = home if home and home != "/root" else (_home_of(name) or "")
        if home:
            return name, home

    found = _user_with_steam()
    if found:
        return found
    return _FALLBACK_USER, _home_of(_FALLBACK_USER) or f"/home/{_FALLBACK_USER}"


def user_name() -> str:
    """Login name of the desktop user (e.g. "deck")."""
    return _resolve_user()[0]


def user_home() -> str:
    """Home directory of the desktop user (e.g. "/home/deck")."""
    return _resolve_user()[1]


def user_path(relative: str = "") -> str:
    """Absolute path under the desktop user's home."""
    return os.path.join(user_home(), relative) if relative else user_home()


def user_owner() -> str:
    """``user:group`` for chown, using the user's primary group."""
    name = user_name()
    try:
        import grp
        import pwd
        group = grp.getgrgid(pwd.getpwnam(name).pw_gid).gr_name
    except Exception:
        group = name
    return f"{name}:{group}"


# ---------------------------------------------------------------------------
# Plugin directory helpers
# ---------------------------------------------------------------------------

def get_plugin_dir() -> str:
    if _DECKY_AVAILABLE:
        return decky.DECKY_PLUGIN_DIR
    return os.path.abspath(os.path.join(os.path.dirname(os.path.realpath(__file__)), ".."))


def get_backend_dir() -> str:
    return os.path.join(get_plugin_dir(), "backend")


def backend_path(filename: str) -> str:
    return os.path.join(get_backend_dir(), filename)


def data_dir() -> str:
    d = os.path.join(get_backend_dir(), "data")
    os.makedirs(d, exist_ok=True)
    return d


def data_path(filename: str) -> str:
    return os.path.join(data_dir(), filename)


def settings_dir() -> str:
    if _DECKY_AVAILABLE:
        return decky.DECKY_PLUGIN_SETTINGS_DIR
    d = os.path.join(get_plugin_dir(), "defaults")
    os.makedirs(d, exist_ok=True)
    return d


# ---------------------------------------------------------------------------
# Steam path resolution
# ---------------------------------------------------------------------------

# Decky runs as root, so ~ is /root/ — the desktop user's home must come first.
_STEAM_PATHS = [
    user_path(".local/share/Steam"),
    user_path(".steam/steam"),
    # Flathub's Steam keeps its data inside the app's sandbox home.
    user_path(".var/app/com.valvesoftware.Steam/.local/share/Steam"),
    os.path.expanduser("~/.steam/steam"),
    os.path.expanduser("~/.local/share/Steam"),
    "/opt/steam/steam",
    "/usr/local/steam",
]


def find_steam_root() -> Optional[str]:
    """Search well-known locations for the Steam installation."""
    for path in _STEAM_PATHS:
        if os.path.isdir(path) and os.path.isfile(os.path.join(path, "steam.sh")):
            return path
    for path in _STEAM_PATHS:
        if os.path.isdir(path):
            return path
    return None


def get_stplugin_dir(steam_root: Optional[str] = None) -> Optional[str]:
    root = steam_root or find_steam_root()
    if root is None:
        return None
    return os.path.join(root, "config", "stplug-in")


def get_depotcache_dir(steam_root: Optional[str] = None) -> Optional[str]:
    root = steam_root or find_steam_root()
    if root is None:
        return None
    return os.path.join(root, "depotcache")


# ---------------------------------------------------------------------------
# SLSsteam paths
# ---------------------------------------------------------------------------

_SLSSTEAM_CANDIDATES = [
    user_path(".local/share/SLSsteam"),
    user_path("SLSsteam"),
    os.path.expanduser("~/.local/share/SLSsteam"),
    os.path.expanduser("~/SLSsteam"),
    "/opt/SLSsteam",
]


def find_slssteam_root() -> str:
    for path in _SLSSTEAM_CANDIDATES:
        if os.path.isdir(path) and os.path.isfile(os.path.join(path, "SLSsteam.so")):
            return path
    # Not installed yet: point at where the installer puts it for the desktop
    # user, not at root's home (Decky runs as root).
    return user_path(".local/share/SLSsteam")


def get_slssteam_config_dir() -> str:
    # SLSsteam reads its config from the desktop user's home, since Steam runs
    # as that user. Root's copy is only honoured if it is the one that exists.
    # Flathub's Steam has its own XDG_CONFIG_HOME inside the app's folder.
    flathub = user_path(".var/app/com.valvesoftware.Steam/config/SLSsteam")
    if os.path.isdir(flathub):
        return flathub
    user_dir = user_path(".config/SLSsteam")
    root_dir = os.path.expanduser("~/.config/SLSsteam")
    if not os.path.isdir(user_dir) and os.path.isdir(root_dir):
        return root_dir
    return user_dir


def get_slssteam_config_path() -> str:
    return os.path.join(get_slssteam_config_dir(), "config.yaml")


def check_slssteam_installed() -> bool:
    for path in _SLSSTEAM_CANDIDATES:
        if os.path.isfile(os.path.join(path, "SLSsteam.so")):
            return True
    return False


# ---------------------------------------------------------------------------
# SLScheevo paths
# ---------------------------------------------------------------------------

_SLSCHEEVO_CANDIDATES = [
    user_path(".local/share/SLScheevo/SLScheevo"),
    os.path.expanduser("~/.local/share/SLScheevo/SLScheevo"),
]


def find_slscheevo_binary() -> Optional[str]:
    """Return path to SLScheevo binary, or None if not found."""
    for path in _SLSCHEEVO_CANDIDATES:
        if os.path.isfile(path):
            return path
    # Check plugin data dir with possible binary names
    scheevo_data = os.path.join(data_dir(), "SLScheevo")
    for name in ("SLScheevo", "SLScheevo-Linux"):
        candidate = os.path.join(scheevo_data, name)
        if os.path.isfile(candidate):
            return candidate
    return None


def get_slscheevo_dir() -> str:
    """Return the directory where SLScheevo is (or should be) installed."""
    binary = find_slscheevo_binary()
    if binary:
        return os.path.dirname(binary)
    return os.path.join(data_dir(), "SLScheevo")


def get_slscheevo_login_token_path() -> Optional[str]:
    """Return path to SLScheevo's saved login token, or None."""
    scheevo_dir = get_slscheevo_dir()
    token_path = os.path.join(scheevo_dir, "data", "saved_logins.encrypted")
    if os.path.isfile(token_path):
        return token_path
    return None


def get_steam_appcache_stats_dir() -> Optional[str]:
    """Return path to Steam/appcache/stats/ directory."""
    root = find_steam_root()
    if root:
        return os.path.join(root, "appcache", "stats")
    return None


# ---------------------------------------------------------------------------
# Legacy injection cleanup
# ---------------------------------------------------------------------------
#
# Before 1.0 the plugin injected the enter-the-wired SLSsteam by adding an
# LD_AUDIT line to /usr/bin/steam or steam.sh.  slsteam-moon injects through
# its own wrapper (or a Flatpak override), and a second auditor aborts Steam,
# so that line only ever gets removed now.


_USR_BIN_STEAM = "/usr/bin/steam"


def _strip_injection(content: str, sls_dir: str) -> str:
    sls_so = os.path.join(sls_dir, "SLSsteam.so")
    return "".join(l for l in content.splitlines(keepends=True)
                   if not ("LD_AUDIT=" in l and sls_so in l))


def remove_slssteam_injection() -> dict:
    """Take our LD_AUDIT line out of /usr/bin/steam and steam.sh.

    Needed before slsteam-moon is installed: it injects through its own
    wrapper, and a second auditor makes any exception abort Steam.
    """
    import subprocess
    sls_dir = find_slssteam_root()
    targets = [_USR_BIN_STEAM] + [os.path.join(c, "steam.sh") for c in _STEAM_PATHS]
    cleaned, errors = [], []
    for target in targets:
        try:
            with open(target, "r", encoding="utf-8") as f:
                content = f.read()
        except OSError:
            continue
        new = _strip_injection(content, sls_dir)
        if new == content:
            continue
        readonly = target == _USR_BIN_STEAM
        if readonly:
            subprocess.run(["steamos-readonly", "disable"], capture_output=True)
        try:
            tmp = target + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(new)
            try:
                os.chmod(tmp, os.stat(target).st_mode)
            except OSError:
                pass
            os.replace(tmp, target)
            cleaned.append(target)
        except Exception as exc:
            errors.append(f"{target}: {exc}")
        finally:
            if readonly:
                subprocess.run(["steamos-readonly", "enable"], capture_output=True)
    return {"success": not errors, "cleaned": cleaned, "errors": errors}


def get_platform_summary() -> dict:
    summary = {
        "steam_root": find_steam_root(),
        "slssteam_installed": check_slssteam_installed(),
        "slssteam_root": find_slssteam_root(),
        "slscheevo_installed": find_slscheevo_binary() is not None,
        "slscheevo_login_ready": get_slscheevo_login_token_path() is not None,
    }
    try:
        from runtime import detect_slssteam_flavor
        summary["slssteam_flavor"] = detect_slssteam_flavor()
    except Exception:
        summary["slssteam_flavor"] = "unknown"
    return summary
