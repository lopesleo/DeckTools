"""Steam Play (Proton) state of a game, read from Steam's text VDF files.

* ``config/config.vdf`` → ``CompatToolMapping``: the compatibility tool the
  user explicitly forced for an app.  A Windows fix only loads under Proton,
  and a game with a native Linux build runs natively unless one is forced.
* ``userdata/<id>/config/localconfig.vdf`` → the app's ``LaunchOptions``, so
  a fix can be merged into what the user already has instead of replacing it.

Parsing is pure; the readers at the bottom take the Steam root explicitly.

Adapted from luatools-moon (https://github.com/swwayps/luatools-moon),
``protoncompat.lua`` and ``launchopts.lua``, licensed AGPL-3.0.  This file is
distributed under the same license; see LICENSE.
"""

from __future__ import annotations

import os
import re
from typing import Optional

# Steam Linux Runtime tools are containers, not Wine: forcing one on a native
# game keeps it native, so a Windows fix still would not load.
NATIVE_RUNTIMES = {
    "steamlinuxruntime",
    "steamlinuxruntime_scout",
    "steamlinuxruntime_soldier",
    "steamlinuxruntime_sniper",
    "steamlinuxruntime_1.0",
}


def is_proton_name(name: Optional[str]) -> bool:
    """Whether a forced tool name means the game runs through Wine."""
    text = str(name or "").strip()
    return bool(text) and text.lower() not in NATIVE_RUNTIMES


def _block_after(text: str, open_pos: int) -> Optional[str]:
    """Inner text of the ``{`` at ``open_pos``, skipping quoted strings."""
    depth = 0
    i = open_pos
    n = len(text)
    while i < n:
        char = text[i]
        if char == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[open_pos + 1:i]
        i += 1
    return None


def _key_block(text: str, key: str) -> Optional[str]:
    """Inner block of ``"key" { ... }``; a string value with that name is skipped."""
    pattern = re.compile(r'"' + re.escape(key) + r'"\s*\{', re.IGNORECASE)
    match = pattern.search(text)
    if not match:
        return None
    return _block_after(text, match.end() - 1)


def _read_value(text: str, start: int) -> Optional[str]:
    """The quoted VDF string starting at or after ``start``, unescaped."""
    quote = text.find('"', start)
    if quote == -1:
        return None
    out = []
    i = quote + 1
    while i < len(text):
        char = text[i]
        if char == "\\" and i + 1 < len(text) and text[i + 1] in '"\\':
            out.append(text[i + 1])
            i += 2
        elif char == '"':
            return "".join(out)
        else:
            out.append(char)
            i += 1
    return None


def tool_for_app(config_vdf: str, appid) -> Optional[str]:
    """Forced compat tool name for ``appid`` from a config.vdf blob.

    "" when the entry exists but is unset, None when the app has no entry.
    The appid is matched as a quoted key followed by ``{``, so "5900" never
    matches inside "285900".
    """
    if not isinstance(config_vdf, str) or not config_vdf:
        return None
    app = str(appid)
    if not app.isdigit():
        return None
    mapping = _key_block(config_vdf, "CompatToolMapping")
    if mapping is None:
        return None
    match = re.search(r'"' + app + r'"\s*\{', mapping)
    if not match:
        return None
    inner = _block_after(mapping, match.end() - 1)
    if inner is None:
        return None
    name = re.search(r'"name"\s*"([^"]*)"', inner, re.IGNORECASE)
    return name.group(1) if name else ""


def launch_options_for_app(localconfig_vdf: str, appid) -> str:
    """The app's LaunchOptions from a localconfig.vdf blob ("" when unset)."""
    if not isinstance(localconfig_vdf, str) or not localconfig_vdf:
        return ""
    app = str(appid)
    if not app.isdigit():
        return ""
    apps = _key_block(localconfig_vdf, "apps")
    if apps is None:
        return ""
    block = _key_block(apps, app)
    if block is None:
        return ""
    marker = re.search(r'"LaunchOptions"', block, re.IGNORECASE)
    if not marker:
        return ""
    return _read_value(block, marker.end()) or ""


# ---------------------------------------------------------------------------
# Readers (file I/O; the Steam root is passed in)
# ---------------------------------------------------------------------------

def _read(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return ""


def forced_tool(steam_root: str, appid) -> Optional[str]:
    """Forced compat tool for an app in this Steam root, or None."""
    if not steam_root:
        return None
    return tool_for_app(_read(os.path.join(steam_root, "config", "config.vdf")), appid)


def is_proton_forced(steam_root: str, appid) -> bool:
    return is_proton_name(forced_tool(steam_root, appid))


def read_launch_options(steam_root: str, appid) -> str:
    """Current launch options, from the first Steam user that has any."""
    userdata = os.path.join(steam_root or "", "userdata")
    try:
        users = sorted(os.listdir(userdata))
    except OSError:
        return ""
    for user in users:
        if not user.isdigit():
            continue
        value = launch_options_for_app(
            _read(os.path.join(userdata, user, "config", "localconfig.vdf")), appid)
        if value:
            return value
    return ""


# ---------------------------------------------------------------------------
# Launch options for an applied fix (pure)
#
# Adapted from luatools-moon fix_overlays.lua and launcherfix.lua (AGPL-3.0).
# ---------------------------------------------------------------------------

FIX_DLLS_MANIFEST = ".decktools_fix_dlls"
FIX_LAUNCHERS_MANIFEST = ".decktools_fix_launchers"

# Wine builtins a fix may proxy.  Wine prefers its builtin for these and would
# skip the fix's DLL, so they need a native-first override.  Private payload
# DLLs (steam_api64, OnlineFix64, ...) have no builtin and load natively
# already: forcing them only adds noise.
_SYSTEM_PROXY = {
    "winmm", "winhttp", "version", "dxgi", "dinput8", "dinput", "dsound", "ddraw",
    "d3d8", "d3d9", "d3d10", "d3d10_1", "d3d10core", "d3d11", "d3d12", "d3d12core",
    "wininet", "wintrust", "dbghelp", "crypt32", "iphlpapi", "opengl32", "ws2_32",
    "xinput1_1", "xinput1_2", "xinput1_3", "xinput1_4", "xinput9_1_0", "xinputuap",
}
_SYSTEM_PROXY_RE = re.compile(r"^(d3dcompiler_\d+|d3dx9_\d+|d3dx10_\d+|d3dx11_\d+)$")

_OVERRIDE_RE = re.compile(r'WINEDLLOVERRIDES=("[^"]*"|\S+)\s*')
_COMMAND = "%command%"


def _is_system_proxy(stem: str) -> bool:
    return stem in _SYSTEM_PROXY or bool(_SYSTEM_PROXY_RE.match(stem))


def build_dll_overrides(dll_names) -> str:
    """``WINEDLLOVERRIDES="a=n,b;b=n,b"`` for the fix's DLLs that shadow a Wine builtin."""
    seen = []
    for name in dll_names or []:
        base = str(name).replace("\\", "/").rsplit("/", 1)[-1].strip()
        if not base.lower().endswith(".dll"):
            continue
        stem = base[:-4].lower()
        if _is_system_proxy(stem) and stem not in seen:
            seen.append(stem)
    if not seen:
        return ""
    return 'WINEDLLOVERRIDES="' + ";".join(f"{s}=n,b" for s in seen) + '"'


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _single_command(text: str) -> str:
    """Keep only the first %command% (a broken earlier merge may have duplicated it)."""
    first = text.find(_COMMAND)
    if first == -1:
        return text
    head = text[:first + len(_COMMAND)]
    tail = text[first + len(_COMMAND):].replace(_COMMAND, "")
    return _squash(head + tail)


def remove_overrides(current: str) -> str:
    """Launch options without any WINEDLLOVERRIDES; "" if nothing else is left."""
    rest = _single_command(_squash(_OVERRIDE_RE.sub("", current or "")))
    return "" if rest in ("", _COMMAND) else rest


def merge_overrides(current: str, overrides: str) -> str:
    """Put ``overrides`` in front of the user's options, idempotently.

    An environment assignment only works before any wrapper (mangohud,
    gamemoderun, ...), so it always goes first; the rest is kept as is and a
    single %command% is guaranteed.
    """
    rest = _single_command(_squash(_OVERRIDE_RE.sub("", current or "")))
    if not overrides:
        return "" if rest in ("", _COMMAND) else rest
    if not rest:
        return f"{overrides} {_COMMAND}"
    if _COMMAND not in rest:
        rest = f"{rest} {_COMMAND}"
    return _squash(f"{overrides} {rest}")


# --- launcher redirect -------------------------------------------------------

def is_launcher(name: str) -> bool:
    base = str(name or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
    return (base == "launcher.exe"
            or bool(re.match(r"^launcher_.+\.exe$", base))
            or bool(re.match(r"^.+_launcher\.exe$", base)))


def pick_launcher(rel_paths) -> Optional[str]:
    """The fix's launcher: an exact ``launcher.exe`` wins, else the shallowest match."""
    best = None
    for raw in rel_paths or []:
        if not isinstance(raw, str) or not is_launcher(raw):
            continue
        rel = raw.replace("\\", "/")
        if rel.startswith("./"):
            rel = rel[2:]
        if rel.rsplit("/", 1)[-1].lower() == "launcher.exe":
            return rel
        if best is None or rel.count("/") < best.count("/"):
            best = rel
    return best


def _safe_rel(rel: str) -> bool:
    parts = rel.split("/")
    return (bool(rel) and not rel.startswith("/") and not re.match(r"^[A-Za-z]:", rel)
            and ".." not in parts and not re.search(r"[\x00\r\n]", rel))


_REDIRECT_START = 'bash -c "cmd=(%command%)"\''
_REDIRECT_END = '; "${cmd[@]}"\''


def build_redirect(rel_path: str) -> str:
    """Replace the game's exe (last word of %command%) with the fix's launcher.

    Proton gets the launcher in place of the game exe, run from the game folder.
    """
    rel = str(rel_path or "").replace("\\", "/")
    if rel.startswith("./"):
        rel = rel[2:]
    if not _safe_rel(rel):
        return ""
    escaped = re.sub(r"[\"$`']", lambda m: "'\''" if m.group(0) == "'" else "\\" + m.group(0), rel)
    return _REDIRECT_START + '; cmd[-1]="$PWD/' + escaped + '"' + _REDIRECT_END


def remove_redirect(current: str) -> str:
    text = current or ""
    start = text.find(_REDIRECT_START)
    if start == -1:
        return text
    end = text.find(_REDIRECT_END, start + len(_REDIRECT_START))
    if end == -1:
        return text
    before = text[:start].strip()
    after = text[end + len(_REDIRECT_END):].strip()
    if not before and not after:
        return ""
    return _squash(" ".join(p for p in (before, _COMMAND, after) if p))


def merge_redirect(current: str, rel_path: str) -> str:
    redirect = build_redirect(rel_path)
    if not redirect:
        return current or ""
    cleaned = remove_redirect(current or "")
    if _COMMAND not in cleaned:
        cleaned = _squash(f"{cleaned} {_COMMAND}")
    last = cleaned.rfind(_COMMAND)
    return (cleaned[:last] + redirect + cleaned[last + len(_COMMAND):]).strip()


def fix_launch_options(current: str, dll_names, launcher_paths) -> str:
    """Full launch options for an applied fix: overrides first, then the redirect."""
    result = remove_redirect(current or "")
    result = merge_overrides(result, build_dll_overrides(dll_names))
    launcher = pick_launcher(launcher_paths)
    if launcher:
        result = merge_redirect(result, launcher)
    return result


def clear_fix_launch_options(current: str) -> str:
    """Launch options with everything a fix added taken out."""
    return remove_overrides(remove_redirect(current or ""))


def read_manifest(install_path: str, name: str) -> list:
    """Lines of a fix manifest written at extraction time (empty if absent)."""
    text = _read(os.path.join(install_path or "", name))
    return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
