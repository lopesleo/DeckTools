"""The per-game fix log (``luatools-fix-log-<appid>.log`` in the game folder).

Pure parsing, so the launch options for an applied fix can be derived from
what the fix actually shipped.  Format, one block per applied fix::

    [FIX]
    Date: 2026-01-01 12:00:00
    Game: Some Game
    Fix Type: Online Fix
    Download URL: https://...
    Launcher: bin/Launcher.exe      (zero or more; only launchers the fix added)
    Files:
    bin/Launcher.exe
    steam_api64.dll
    [/FIX]

Blocks are separated by ``---``.  Older logs have no ``Launcher:`` lines and
are still read correctly.
"""

from __future__ import annotations

from typing import Dict, List


def parse_fix_log(text: str) -> List[Dict]:
    """Applied fixes, oldest first: ``{date, type, url, files, launchers}``."""
    entries: List[Dict] = []
    if not isinstance(text, str) or "[FIX]" not in text:
        return entries
    for block in text.split("[FIX]")[1:]:
        entry = {"date": "", "type": "", "url": "", "files": [], "launchers": []}
        in_files = False
        for raw in block.splitlines():
            line = raw.strip()
            if line in ("[/FIX]", "---"):
                break
            if in_files:
                if line:
                    entry["files"].append(line.replace("\\", "/"))
                continue
            if line == "Files:":
                in_files = True
            elif line.startswith("Date:"):
                entry["date"] = line[len("Date:"):].strip()
            elif line.startswith("Fix Type:"):
                entry["type"] = line[len("Fix Type:"):].strip()
            elif line.startswith("Download URL:"):
                entry["url"] = line[len("Download URL:"):].strip()
            elif line.startswith("Launcher:"):
                value = line[len("Launcher:"):].strip()
                if value:
                    entry["launchers"].append(value.replace("\\", "/"))
        entries.append(entry)
    return entries


def applied_payload(text: str) -> Dict[str, List[str]]:
    """Every file and launcher across the applied fixes, without duplicates."""
    files: List[str] = []
    launchers: List[str] = []
    for entry in parse_fix_log(text):
        for name in entry["files"]:
            if name not in files:
                files.append(name)
        for name in entry["launchers"]:
            if name not in launchers:
                launchers.append(name)
    return {"files": files, "launchers": launchers}
