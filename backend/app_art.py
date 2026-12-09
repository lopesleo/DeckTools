"""Game art from Steam's own library cache.

Steam keeps every app's art under ``{steam_root}/appcache/librarycache/{appid}/``,
either loose or inside a hash-named folder (newer apps), and serves that folder
to its UI as ``https://steamloopback.host/assets/{appid}/...``. Reading it here
gives the right art for new games, whose CDN paths carry a hash we cannot guess,
and works offline.
"""

import os
from typing import Dict, Iterable, List

# Preferred file names per kind, best first. Localised variants
# (header_brazilian.jpg, ...) are left out: the base file always exists too.
_KINDS = {
    "hero": ("library_hero.jpg",),
    "logo": ("logo.png",),
    "header": ("library_header.jpg", "header.jpg"),
    "capsule": ("library_600x900.jpg", "library_capsule.jpg"),
}


def pick_art(relpaths: Iterable[str]) -> Dict[str, str]:
    """Choose one file per kind from paths relative to the app's cache folder.

    Pure: ``relpaths`` look like ``"header.jpg"`` or ``"<hash>/logo.png"``.
    Returns ``{kind: relpath}`` for the kinds that were found.
    """
    by_name: Dict[str, List[str]] = {}
    for rel in relpaths:
        rel = rel.replace("\\", "/").strip("/")
        if not rel or rel.count("/") > 1:
            continue
        by_name.setdefault(rel.rsplit("/", 1)[-1], []).append(rel)
    art: Dict[str, str] = {}
    for kind, names in _KINDS.items():
        for name in names:
            if by_name.get(name):
                # Several hash folders can hold the same name after an art
                # update; the shortest/lexically-first path is stable.
                art[kind] = sorted(by_name[name])[0]
                break
    return art


def _app_files(cache_dir: str) -> List[str]:
    files: List[str] = []
    try:
        for entry in os.scandir(cache_dir):
            if entry.is_file():
                files.append(entry.name)
            elif entry.is_dir():
                for sub in os.scandir(entry.path):
                    if sub.is_file():
                        files.append(f"{entry.name}/{sub.name}")
    except OSError:
        pass
    return files


def get_app_art(appids: Iterable[int]) -> Dict:
    """``{success, art: {appid: {kind: url}}}`` with steamloopback URLs."""
    from paths import find_steam_root

    root = find_steam_root()
    out: Dict[str, Dict[str, str]] = {}
    if not root:
        return {"success": True, "art": out}
    base = os.path.join(root, "appcache", "librarycache")
    for appid in appids:
        try:
            appid = int(appid)
        except (TypeError, ValueError):
            continue
        picked = pick_art(_app_files(os.path.join(base, str(appid))))
        if picked:
            out[str(appid)] = {
                kind: f"https://steamloopback.host/assets/{appid}/{rel}" for kind, rel in picked.items()
            }
    return {"success": True, "art": out}
