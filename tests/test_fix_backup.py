"""Revert records: back up what a fix overwrites, restore it on unfix."""

import json
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import fix_backup  # noqa: E402
import fixes  # noqa: E402


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class RecorderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.game = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def _apply(self, key, files):
        rec = fix_backup.Recorder(self.game, 7, key)
        for rel, text in files.items():
            rec.before(rel)
            _write(os.path.join(self.game, rel), text)
            rec.after(rel)
        self.assertTrue(rec.save())
        return rec

    def test_record_matches_the_original_luatools_layout(self):
        _write(os.path.join(self.game, "bin", "game.exe"), "original")
        self._apply("3ba1a3f3-0704-41ea-8abd-3ac1d3876908", {"bin/game.exe": "cracked", "winmm.dll": "new"})
        record = json.loads(_read(os.path.join(self.game, ".luatools-fix", "3ba1a3f3-0704-41ea-8abd-3ac1d3876908.json")))
        self.assertEqual(record["appId"], 7)
        by_path = {e["relativePath"]: e for e in record["files"]}
        self.assertEqual(by_path["bin/game.exe"]["action"], "modified")
        self.assertEqual(by_path["bin/game.exe"]["backupPath"], "3ba1a3f3-0704-41ea-8abd-3ac1d3876908/bin/game.exe.bak")
        self.assertEqual(by_path["winmm.dll"]["action"], "added")
        self.assertTrue(by_path["winmm.dll"]["hashAfter"])

    def test_revert_restores_originals_and_removes_added(self):
        _write(os.path.join(self.game, "game.exe"), "original")
        self._apply("k", {"game.exe": "cracked", "winmm.dll": "new"})
        result = fix_backup.revert(self.game, "k")
        self.assertTrue(result["ok"])
        self.assertEqual((result["restored"], result["deleted"]), (1, 1))
        self.assertEqual(_read(os.path.join(self.game, "game.exe")), "original")
        self.assertFalse(os.path.exists(os.path.join(self.game, "winmm.dll")))
        self.assertFalse(os.path.exists(os.path.join(self.game, ".luatools-fix")))

    def test_file_changed_after_the_fix_is_a_conflict_and_keeps_backups(self):
        _write(os.path.join(self.game, "game.exe"), "original")
        self._apply("k", {"game.exe": "cracked"})
        _write(os.path.join(self.game, "game.exe"), "another fix")
        result = fix_backup.revert(self.game, "k")
        self.assertFalse(result["ok"])
        self.assertEqual((result["conflicts"], result["conflictFile"]), (1, "game.exe"))
        self.assertEqual(_read(os.path.join(self.game, "game.exe")), "another fix")
        self.assertIsNotNone(fix_backup.read_record(self.game, "k"))

    def test_reapplying_keeps_the_first_original(self):
        _write(os.path.join(self.game, "game.exe"), "original")
        self._apply("k", {"game.exe": "cracked v1"})
        self._apply("k", {"game.exe": "cracked v2"})
        self.assertTrue(fix_backup.revert(self.game, "k")["ok"])
        self.assertEqual(_read(os.path.join(self.game, "game.exe")), "original")

    def test_record_cannot_reach_outside_the_game(self):
        outside = os.path.join(self.game, "..", "keep.txt")
        _write(os.path.join(self.game, ".luatools-fix", "k.json"), json.dumps({"files": [
            {"relativePath": "../keep.txt", "action": "added"}]}))
        _write(os.path.abspath(outside), "x")
        try:
            result = fix_backup.revert(self.game, "k")
            self.assertEqual(result["errors"], 1)
            self.assertTrue(os.path.exists(os.path.abspath(outside)))
        finally:
            os.remove(os.path.abspath(outside))

    def test_safe_key(self):
        self.assertEqual(fix_backup.safe_key("online-fix:5e01/x"), "online-fix_5e01_x")
        self.assertEqual(fix_backup.safe_key("../.."), "fix")


class UnfixRestoresTests(unittest.TestCase):
    def test_apply_then_unfix_brings_the_game_back(self):
        with tempfile.TemporaryDirectory() as game, tempfile.TemporaryDirectory() as tmp:
            _write(os.path.join(game, "Game.exe"), "original exe")
            _write(os.path.join(game, "steam_api64.dll"), "original api")
            archive = os.path.join(tmp, "fix.zip")
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("Game.exe", "cracked exe")
                zf.writestr("steam_api64.dll", "emu api")
                zf.writestr("OnlineFix.ini", "cfg")
            fixes._extract_fix_sync(7, archive, game, "Generic Fix", "G", "https://x/f.zip")
            self.assertEqual(_read(os.path.join(game, "Game.exe")), "cracked exe")
            log = _read(os.path.join(game, "luatools-fix-log-7.log"))
            self.assertIn("Record: generic-fix", log)

            fixes._unfix_game_worker(7, game)
            state = fixes._get_unfix_state(7)
            self.assertEqual(state["status"], "done")
            self.assertEqual((state["filesRestored"], state["filesRemoved"]), (2, 1))
            self.assertEqual(_read(os.path.join(game, "Game.exe")), "original exe")
            self.assertEqual(_read(os.path.join(game, "steam_api64.dll")), "original api")
            self.assertFalse(os.path.exists(os.path.join(game, "OnlineFix.ini")))
            self.assertFalse(os.path.exists(os.path.join(game, "luatools-fix-log-7.log")))

    def test_conflicting_revert_keeps_its_log_entry(self):
        with tempfile.TemporaryDirectory() as game, tempfile.TemporaryDirectory() as tmp:
            _write(os.path.join(game, "Game.exe"), "original")
            archive = os.path.join(tmp, "fix.zip")
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("Game.exe", "cracked")
            fixes._extract_fix_sync(8, archive, game, "Generic Fix", "G", "https://x/f.zip")
            _write(os.path.join(game, "Game.exe"), "changed later")
            fixes._unfix_game_worker(8, game)
            state = fixes._get_unfix_state(8)
            self.assertEqual((state["status"], state["errorCode"]), ("failed", "revert_conflict"))
            self.assertIn("Record: generic-fix", _read(os.path.join(game, "luatools-fix-log-8.log")))

    def test_catalog_key(self):
        uuid = "3ba1a3f3-0704-41ea-8abd-3ac1d3876908"
        self.assertEqual(fixes.fix_record_key("x", "luatools", uuid), uuid)
        self.assertEqual(fixes.fix_record_key("x", "ryuu", "12"), "ryuu-12")
        self.assertEqual(fixes.fix_record_key("Online Fix (Unsteam)"), "online-fix-unsteam")


if __name__ == "__main__":
    unittest.main()
