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
# ACCELA paths
# ---------------------------------------------------------------------------

_ACCELA_CANDIDATES = [
    user_path(".local/share/ACCELA"),
    user_path("accela"),
    os.path.expanduser("~/.local/share/ACCELA"),
    os.path.expanduser("~/accela"),
]


def find_accela_root() -> Optional[str]:
    for path in _ACCELA_CANDIDATES:
        if os.path.isdir(path):
            return path
    return None


def check_accela_installed() -> bool:
    return find_accela_root() is not None


def get_accela_run_script() -> Optional[str]:
    accela_dir = find_accela_root()
    if not accela_dir:
        return None
    for name in ("launch_debug.sh", "run.sh"):
        script = os.path.join(accela_dir, name)
        if os.path.isfile(script):
            return script
    return None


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
# SLSsteam injection verification
# ---------------------------------------------------------------------------
#
# On SteamOS/Steam Deck, the correct injection target is /usr/bin/steam
# (on the read-only rootfs — never overwritten by Steam updates).
# We add LD_AUDIT before the final `exec` line in that file.
# Requires steamos-readonly disable/enable around the write.
#
# steam.sh (~/.local/share/Steam/steam.sh) is overwritten by Steam client
# updates and is NOT a reliable injection target on SteamOS.
#
# DO NOT use:
#   - ~/.config/environment.d/ (applies to ALL user services — causes boot freeze)
#   - LD_PRELOAD (Steam bootstrap strips it before re-exec)


_USR_BIN_STEAM = "/usr/bin/steam"


def _check_process_injected() -> bool:
    """Return True if SLSsteam.so is actually mapped into any running process."""
    try:
        import glob as _glob
        for maps_path in _glob.glob("/proc/*/maps"):
            try:
                with open(maps_path, "r", errors="replace") as _f:
                    if "SLSsteam.so" in _f.read():
                        return True
            except Exception:
                continue
    except Exception:
        pass
    return False


def _ld_audit_line(sls_dir: str) -> str:
    lib_inject = os.path.join(sls_dir, "library-inject.so")
    sls_so = os.path.join(sls_dir, "SLSsteam.so")
    if os.path.isfile(lib_inject):
        return f"export LD_AUDIT={lib_inject}:{sls_so}"
    return f"export LD_AUDIT={sls_so}"


def _is_patched(content: str, sls_dir: str) -> bool:
    sls_so = os.path.join(sls_dir, "SLSsteam.so")
    return "export LD_AUDIT=" in content and sls_so in content


def _patch_usr_bin_steam(sls_dir: str) -> dict:
    """Patch /usr/bin/steam by inserting LD_AUDIT before the final exec line."""
    import subprocess
    target = _USR_BIN_STEAM
    try:
        with open(target, "r", encoding="utf-8") as f:
            content = f.read()
    except Exception as exc:
        return {"patched": False, "already_ok": False, "error": f"read {target}: {exc}"}

    if _is_patched(content, sls_dir):
        return {"patched": False, "already_ok": True, "method": "usr_bin_steam", "error": None}

    ld_audit = _ld_audit_line(sls_dir)
    lines = content.splitlines(keepends=True)

    # Find last exec line
    exec_idx = None
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].lstrip().startswith("exec "):
            exec_idx = i
            break

    if exec_idx is None:
        return {"patched": False, "already_ok": False, "error": "exec line not found in /usr/bin/steam"}

    lines.insert(exec_idx, ld_audit + "\n")
    new_content = "".join(lines)

    try:
        subprocess.run(["steamos-readonly", "disable"], check=True, capture_output=True)
    except Exception:
        pass  # may already be disabled or not available

    try:
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(new_content)
        # Keep the executable bit: a fresh file is 0644 and Steam would not start.
        os.chmod(tmp, os.stat(target).st_mode)
        os.replace(tmp, target)
        result = {"patched": True, "already_ok": False, "method": "usr_bin_steam", "error": None}
    except Exception as exc:
        result = {"patched": False, "already_ok": False, "error": f"write {target}: {exc}"}

    try:
        subprocess.run(["steamos-readonly", "enable"], check=True, capture_output=True)
    except Exception:
        pass

    return result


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


def verify_slssteam_injected() -> dict:
    if not check_slssteam_installed():
        return {"patched": False, "already_ok": False, "error": "SLSsteam not installed"}

    # slsteam-moon injects through its own wrapper; adding our LD_AUDIT line
    # on top would load SLSsteam twice, which aborts Steam.
    try:
        from runtime import detect_slssteam_flavor
        if detect_slssteam_flavor() == "slsteam-moon":
            return {"patched": False, "already_ok": True, "method": "slsteam-moon wrapper", "error": None}
    except Exception:
        pass

    # 1. Best check: SLSsteam.so actually loaded in a running process
    if _check_process_injected():
        return {"patched": False, "already_ok": True, "method": "active", "error": None}

    sls_dir = find_slssteam_root()

    # 2. Primary: patch /usr/bin/steam (survives Steam updates on SteamOS)
    if os.path.isfile(_USR_BIN_STEAM):
        try:
            with open(_USR_BIN_STEAM, "r", encoding="utf-8") as f:
                content = f.read()
            if _is_patched(content, sls_dir):
                return {"patched": False, "already_ok": True, "method": "usr_bin_steam", "error": None}
        except Exception:
            pass
        return _patch_usr_bin_steam(sls_dir)

    # 3. Fallback: patch steam.sh (desktop Linux)
    steam_sh = None
    for candidate in _STEAM_PATHS:
        path = os.path.join(candidate, "steam.sh")
        if os.path.isfile(path):
            steam_sh = path
            break

    if not steam_sh:
        return {"patched": False, "already_ok": False, "error": "steam.sh not found"}

    try:
        with open(steam_sh, "r", encoding="utf-8") as f:
            content = f.read()
    except Exception as exc:
        return {"patched": False, "already_ok": False, "error": f"read failed: {exc}"}

    if _is_patched(content, sls_dir):
        return {"patched": False, "already_ok": True, "method": "steam.sh_ld_audit", "error": None}

    try:
        ld_audit = _ld_audit_line(sls_dir)
        lines = content.splitlines(keepends=True)
        sls_so = os.path.join(sls_dir, "SLSsteam.so")

        # Drop stale SLSsteam LD_AUDIT lines before re-inserting.
        lines = [
            l for l in lines
            if not ("LD_AUDIT=" in l and sls_so in l)
        ]

        # Prefer insertion right before the real Steam client launch.
        insert_idx = None
        for i, line in enumerate(lines):
            if '"$STEAMROOT/$STEAMEXEPATH" "$@"' in line:
                insert_idx = i
                break

        # Fallback for unexpected script variants: before last non-steamcmd exec.
        if insert_idx is None:
            for i in range(len(lines) - 1, -1, -1):
                stripped = lines[i].lstrip()
                if stripped.startswith("exec ") and "steamcmd.sh" not in stripped:
                    insert_idx = i
                    break

        if insert_idx is None:
            insert_idx = len(lines)

        lines.insert(insert_idx, ld_audit + "\n")
        tmp = steam_sh + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("".join(lines))
        os.chmod(tmp, os.stat(steam_sh).st_mode)
        os.replace(tmp, steam_sh)
        return {"patched": True, "already_ok": False, "method": "steam.sh_ld_audit", "error": None}
    except Exception as exc:
        return {"patched": False, "already_ok": False, "error": f"write failed: {exc}"}


def get_platform_summary() -> dict:
    summary = {
        "steam_root": find_steam_root(),
        "slssteam_installed": check_slssteam_installed(),
        "slssteam_root": find_slssteam_root(),
        "accela_installed": check_accela_installed(),
        "accela_dir": find_accela_root(),
        "slscheevo_installed": find_slscheevo_binary() is not None,
        "slscheevo_login_ready": get_slscheevo_login_token_path() is not None,
    }
    if summary["slssteam_installed"]:
        summary["slssteam_injection"] = verify_slssteam_injected()
    try:
        from runtime import detect_slssteam_flavor
        summary["slssteam_flavor"] = detect_slssteam_flavor()
    except Exception:
        summary["slssteam_flavor"] = "unknown"
    return summary
