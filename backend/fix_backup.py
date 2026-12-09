"""Undoable fixes: back up what a fix overwrites, put it back on revert.

Same on-disk shape as the original LuaTools (madoiscool/LuaTools,
``ManifestJobFactory.ApplyDenuvoFix`` / ``RevertDenuvoFix``), so a game folder
shared with a Windows install reverts from either side::

    <game>/.luatools-fix/<key>.json          the revert record
    <game>/.luatools-fix/<key>/<rel>.bak     originals the fix replaced

Each record entry is ``added`` (the fix created the file) or ``modified`` (it
replaced one, whose original is the ``.bak``), with the SHA-256 the file had
after the fix.  A revert only touches files that still carry that hash, so a
fix layered on top later is never thrown away: that is reported as a conflict.
Backups stay until a revert fully succeeds, which makes a failed revert (a
file locked by the running game) safe to retry.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from datetime import datetime, timezone
from typing import Dict, List, Optional

FIX_DIR = ".luatools-fix"


def safe_key(fix_id: str) -> str:
    """A fix id as a file name: path separators and odd characters become ``_``."""
    key = re.sub(r"[^A-Za-z0-9._-]", "_", str(fix_id or "")).strip("._")
    return key[:120] or "fix"


def _sha256(path: str) -> Optional[str]:
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return None


def _inside(root: str, rel: str) -> Optional[str]:
    """``root/rel`` resolved, or None when it would leave ``root``."""
    rel = str(rel or "").replace("\\", "/")
    if not rel or rel.startswith("/"):
        return None
    base = os.path.realpath(root)
    full = os.path.realpath(os.path.join(base, rel))
    return full if full.startswith(base + os.sep) else None


def record_path(install_path: str, key: str) -> str:
    return os.path.join(install_path, FIX_DIR, f"{safe_key(key)}.json")


def read_record(install_path: str, key: str) -> Optional[Dict]:
    try:
        with open(record_path(install_path, key), "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) and isinstance(data.get("files"), list) else None
    except (OSError, ValueError):
        return None


def applied_keys(install_path: str) -> List[str]:
    """Keys of every fix with a revert record in this game folder."""
    try:
        names = os.listdir(os.path.join(install_path, FIX_DIR))
    except OSError:
        return []
    return sorted(n[:-5] for n in names if n.endswith(".json"))


class Recorder:
    """Call ``before(rel)`` right before a fix writes a file and ``after(rel)``
    once it is written; ``save()`` writes the record.  Applying the same key
    again extends its record: originals already backed up are kept."""

    def __init__(self, install_path: str, appid: int, fix_id: str):
        self.install_path = install_path
        self.key = safe_key(fix_id)
        self.fix_dir = os.path.join(install_path, FIX_DIR)
        previous = read_record(install_path, self.key) or {}
        self.record = {
            "appId": int(appid),
            "fixId": str(fix_id),
            "appliedAt": datetime.now(timezone.utc).isoformat(),
            "files": [],
        }
        self.entries: Dict[str, Dict] = {}
        for entry in previous.get("files", []):
            if isinstance(entry, dict) and entry.get("relativePath"):
                self.entries[entry["relativePath"]] = entry
        self.failed = 0

    def before(self, rel: str) -> None:
        rel = rel.replace("\\", "/")
        if rel in self.entries:
            return  # the original is already safe
        dest = _inside(self.install_path, rel)
        if dest is None:
            return
        if not os.path.isfile(dest):
            self.entries[rel] = {"relativePath": rel, "action": "added"}
            return
        bak_rel = f"{self.key}/{rel}.bak"
        bak = os.path.join(self.fix_dir, bak_rel)
        try:
            if not os.path.exists(bak):  # never clobber a known-good backup
                os.makedirs(os.path.dirname(bak), exist_ok=True)
                shutil.copy2(dest, bak)
            self.entries[rel] = {"relativePath": rel, "action": "modified", "backupPath": bak_rel,
                                 "hashBefore": _sha256(bak)}
        except OSError:
            self.failed += 1

    def after(self, rel: str) -> None:
        rel = rel.replace("\\", "/")
        entry = self.entries.get(rel)
        dest = _inside(self.install_path, rel)
        if entry is not None and dest is not None:
            entry["hashAfter"] = _sha256(dest)

    def save(self) -> bool:
        # An "added" file that is gone again (a nested archive unpacked and
        # deleted) has nothing to revert.
        files = [e for e in self.entries.values()
                 if e["action"] == "modified" or os.path.exists(os.path.join(self.install_path, e["relativePath"]))]
        if not files:
            return False
        self.record["files"] = files
        try:
            os.makedirs(self.fix_dir, exist_ok=True)
            with open(record_path(self.install_path, self.key), "w", encoding="utf-8") as handle:
                json.dump(self.record, handle, indent=2)
            return True
        except OSError:
            return False


def revert(install_path: str, key: str) -> Dict:
    """Undo one fix from its record.

    ``{"ok", "restored", "deleted", "conflicts", "conflictFile", "errors"}``;
    ``ok`` False with nothing done when there is no record.
    """
    result = {"ok": False, "restored": 0, "deleted": 0, "conflicts": 0, "conflictFile": "", "errors": 0}
    record = read_record(install_path, key)
    if record is None:
        result["errors"] = 1
        return result
    fix_dir = os.path.join(install_path, FIX_DIR)
    for entry in record["files"]:
        if not isinstance(entry, dict):
            continue
        rel = entry.get("relativePath", "")
        dest = _inside(install_path, rel)
        if dest is None:
            result["errors"] += 1
            continue
        after, before = entry.get("hashAfter"), entry.get("hashBefore")
        try:
            if entry.get("action") == "modified":
                bak = _inside(fix_dir, entry.get("backupPath") or "")
                if bak is None or not os.path.isfile(bak):
                    result["errors"] += 1  # the original is gone: never report this as clean
                    continue
                if os.path.exists(dest):
                    current = _sha256(dest)
                    if after and current not in (after, before):
                        result["conflicts"] += 1
                        result["conflictFile"] = result["conflictFile"] or rel
                        continue
                shutil.copy2(bak, dest)
                result["restored"] += 1
            elif entry.get("action") == "added" and os.path.exists(dest):
                if after and _sha256(dest) != after:
                    result["conflicts"] += 1
                    result["conflictFile"] = result["conflictFile"] or rel
                    continue
                os.remove(dest)
                result["deleted"] += 1
        except OSError:
            result["errors"] += 1

    if result["conflicts"] or result["errors"]:
        return result  # backups and record stay, so the revert can be retried
    shutil.rmtree(os.path.join(fix_dir, safe_key(key)), ignore_errors=True)
    try:
        os.remove(record_path(install_path, key))
    except OSError:
        pass
    try:
        os.rmdir(fix_dir)  # only when empty
    except OSError:
        pass
    result["ok"] = True
    return result
