"""Tests for the desktop-user resolution in backend/paths.py.

Run from the repository root:  python -m unittest discover -s tests
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import paths  # noqa: E402

_ENV_KEYS = ("DECKY_USER", "DECKY_USER_HOME", "SUDO_USER")


class UserResolutionTests(unittest.TestCase):
    def setUp(self):
        paths._resolve_user.cache_clear()
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        for key in _ENV_KEYS:
            os.environ.pop(key, None)
        # No real accounts: keep the tests independent of the machine.
        self._scan = mock.patch.object(paths, "_user_with_steam", return_value=None)
        self._scan.start()
        self._home = mock.patch.object(paths, "_home_of", return_value=None)
        self._home.start()

    def tearDown(self):
        self._home.stop()
        self._scan.stop()
        self._env.stop()
        paths._resolve_user.cache_clear()

    def test_decky_environment_wins(self):
        os.environ.update(DECKY_USER="bazzite", DECKY_USER_HOME="/var/home/bazzite",
                          SUDO_USER="other")
        self.assertEqual(paths.user_name(), "bazzite")
        self.assertEqual(paths.user_home(), "/var/home/bazzite")
        self.assertEqual(paths.user_path(".local/share/Steam"),
                         os.path.join("/var/home/bazzite", ".local/share/Steam"))

    def test_root_is_never_the_desktop_user(self):
        os.environ.update(DECKY_USER="root", DECKY_USER_HOME="/root")
        self.assertEqual(paths.user_name(), "deck")
        self.assertEqual(paths.user_home(), "/home/deck")

    def test_sudo_user_needs_a_resolvable_home(self):
        os.environ.update(SUDO_USER="leo")
        with mock.patch.object(paths, "_home_of", return_value="/home/leo"):
            paths._resolve_user.cache_clear()
            self.assertEqual(paths.user_home(), "/home/leo")

    def test_steam_owner_scan_before_fallback(self):
        with mock.patch.object(paths, "_user_with_steam",
                               return_value=("ally", "/home/ally")):
            paths._resolve_user.cache_clear()
            self.assertEqual(paths.user_name(), "ally")

    def test_fallback_is_steam_deck_default(self):
        self.assertEqual(paths.user_name(), "deck")
        self.assertEqual(paths.user_home(), "/home/deck")

    def test_owner_falls_back_to_same_name_group(self):
        os.environ.update(DECKY_USER="leo", DECKY_USER_HOME="/home/leo")
        with mock.patch.dict(sys.modules, {"grp": None}):
            self.assertEqual(paths.user_owner(), "leo:leo")


if __name__ == "__main__":
    unittest.main()
