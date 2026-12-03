"""Version pinning for slsteam-moon (phase C3).

slsteam-moon keeps every manifest it has seen in ``~/.config/SLSsteam/manifests``
(its ``ManifestStore``) and Steam's own ``depotcache``, both as
``<depot>_<gid>.manifest``.  ``config.yaml`` can pin a depot to one of them::

    ManifestPins:
      1245620:
        locked: true
        depots:
          1245621: "7187163469349553917"

gids are strings (uint64 does not fit YAML ints safely).  ``locked`` stops
Steam from updating the app.  Format checked against slsteam-moon's
``src/config.cpp`` (``ManifestPins`` parser) on 03/12/2026.

Uninstalling a game purges its pins and archived manifests: upstream shipped
both of those as later fixes (luatools-moon ``29a21d99``, ``68369250``).
"""

from __future__ import annotations

import os
import re
from typing import Dict, List

from paths import find_steam_root, get_slssteam_config_dir, get_slssteam_config_path

try:
    import decky  # type: ignore
    logger = decky.logger
except ImportError:
    import logging
    logger = logging.getLogger("decktools")

_MANIFEST_RE = re.compile(r"^(\d+)_(\d+)\.manifest$")


# ---------------------------------------------------------------------------
# Pure: the ManifestPins block
# ---------------------------------------------------------------------------

def parse_pins(block_body: str) -> Dict[int, Dict]:
    """``{appid: {"locked": bool, "depots": {depot: gid_str}}}`` from the block's body.

    Malformed entries are skipped, as slsteam-moon itself does.
    """
    pins: Dict[int, Dict] = {}
    app = None
    in_depots = False
    for raw in block_body.splitlines():
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        key, _, value = raw.strip().partition(":")
        key = key.strip().strip('"\'')
        value = value.strip().strip('"\'')
        if indent <= 2:
            app = int(key) if key.isdigit() and not value else None
            if app:
                pins[app] = {"locked": False, "depots": {}}
            in_depots = False
        elif app is None:
            continue
        elif indent <= 4:
            in_depots = key == "depots" and not value
            if key == "locked":
                pins[app]["locked"] = value.lower() in ("true", "yes")
        elif in_depots and key.isdigit() and value.isdigit() and int(value):
            pins[app]["depots"][int(key)] = value
    return {a: p for a, p in pins.items() if p["depots"] or p["locked"]}


def emit_pins(pins: Dict[int, Dict]) -> str:
    """The whole ``ManifestPins:`` block ("" when there are no pins)."""
    apps = {a: p for a, p in pins.items() if p.get("depots")}
    if not apps:
        return ""
    out = ["ManifestPins:"]
    for appid in sorted(apps):
        entry = apps[appid]
        out.append(f"  {appid}:")
        out.append(f"    locked: {'true' if entry.get('locked') else 'false'}")
        out.append("    depots:")
        for depot in sorted(entry["depots"]):
            out.append(f'      {depot}: "{entry["depots"][depot]}"')
    return "\n".join(out) + "\n"


def archived_versions(filenames, depots) -> Dict[int, List[str]]:
    """gids available per depot from ``<depot>_<gid>.manifest`` file names."""
    wanted = {int(d) for d in depots}
    found: Dict[int, List[str]] = {d: [] for d in sorted(wanted)}
    for name in filenames:
        match = _MANIFEST_RE.match(name)
        if match and int(match.group(1)) in wanted and match.group(2) not in found[int(match.group(1))]:
            found[int(match.group(1))].append(match.group(2))
    for gids in found.values():
        gids.sort(key=int)
    return found


# ---------------------------------------------------------------------------
# I/O
# ---------------------------------------------------------------------------

def store_dir() -> str:
    return os.path.join(get_slssteam_config_dir(), "manifests")


def _manifest_dirs() -> List[str]:
    dirs = [store_dir()]
    root = find_steam_root()
    if root:
        dirs.append(os.path.join(root, "depotcache"))
    return [d for d in dirs if os.path.isdir(d)]


def _read_config() -> str:
    try:
        with open(get_slssteam_config_path(), "r", encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def _load_pins() -> Dict[int, Dict]:
    from slssteam_config import top_level_block
    return parse_pins(top_level_block(_read_config(), "ManifestPins"))


def _save_pins(pins: Dict[int, Dict]) -> None:
    from slssteam_config import _edit_config_text, replace_top_level_block
    _edit_config_text(lambda text: replace_top_level_block(text, "ManifestPins", emit_pins(pins)))


def _app_depots(appid: int) -> List[int]:
    """Depots of the app, from its stplug-in .lua (addappid lines other than the app)."""
    root = find_steam_root()
    if not root:
        return []
    try:
        with open(os.path.join(root, "config", "stplug-in", f"{int(appid)}.lua"), "r",
                  encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return []
    depots = []
    for match in re.finditer(r"addappid\(\s*(\d+)\s*,\s*\d+\s*,\s*\"[0-9a-fA-F]{64}\"", text):
        depot = int(match.group(1))
        if depot != int(appid) and depot not in depots:
            depots.append(depot)
    return depots


def get_pins(appid: int) -> Dict:
    appid = int(appid)
    depots = _app_depots(appid)
    names: List[str] = []
    for directory in _manifest_dirs():
        try:
            names.extend(os.listdir(directory))
        except OSError:
            pass
    pin = _load_pins().get(appid, {"locked": False, "depots": {}})
    return {
        "success": True,
        "locked": bool(pin.get("locked")),
        "depots": [
            {"depot": depot, "versions": versions, "pinned": pin["depots"].get(depot, "")}
            for depot, versions in archived_versions(names, depots).items()
        ],
    }


def set_pin(appid: int, depot: int, gid: str, locked: bool) -> Dict:
    """Pin ``depot`` to ``gid`` ("" unpins it) and set the app's update lock."""
    appid, depot, gid = int(appid), int(depot), str(gid or "").strip()
    if gid and not gid.isdigit():
        return {"success": False, "error": "invalid_gid"}
    pins = _load_pins()
    entry = pins.setdefault(appid, {"locked": False, "depots": {}})
    if gid:
        entry["depots"][depot] = gid
    else:
        entry["depots"].pop(depot, None)
    entry["locked"] = bool(locked)
    if not entry["depots"]:
        pins.pop(appid, None)
    try:
        _save_pins(pins)
    except Exception as exc:
        return {"success": False, "error": str(exc)}
    return get_pins(appid)


def purge_app(appid: int, depots=None) -> Dict:
    """Drop an uninstalled app's pins and its archived manifests from the store."""
    appid = int(appid)
    removed = 0
    pins = _load_pins()
    if appid in pins:
        depots = list(depots or []) + list(pins[appid]["depots"])
        pins.pop(appid)
        try:
            _save_pins(pins)
        except Exception as exc:
            logger.warning(f"DeckTools: could not purge pins of {appid}: {exc}")
    depot_set = {int(d) for d in (depots if depots is not None else _app_depots(appid))}
    directory = store_dir()
    if depot_set and os.path.isdir(directory):
        for name in os.listdir(directory):
            match = _MANIFEST_RE.match(name)
            if match and int(match.group(1)) in depot_set:
                try:
                    os.remove(os.path.join(directory, name))
                    removed += 1
                except OSError:
                    pass
    return {"success": True, "manifestsRemoved": removed}
