import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import runtime  # noqa: E402


class FlavorTests(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(runtime.classify_flavor("#!/bin/sh\n# slsteam-moon wrapper. Injects", "", False),
                         "slsteam-moon")
        self.assertEqual(runtime.classify_flavor("", "Exec=steam\nX-SLSteamMoon-Patched=true", True),
                         "slsteam-moon")
        self.assertEqual(runtime.classify_flavor("", "", True), "enter-the-wired")
        self.assertEqual(runtime.classify_flavor("", "", False), "none")

    def test_engine_only_on_moon(self):
        self.assertEqual(runtime.resolve_engine("steam", "slsteam-moon"), "steam")
        self.assertEqual(runtime.resolve_engine("steam", "enter-the-wired"), "ddm")
        self.assertEqual(runtime.resolve_engine("ddm", "slsteam-moon"), "ddm")
        self.assertEqual(runtime.resolve_engine("", "none"), "ddm")

    def test_setting_roundtrip_and_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(runtime, "data_path", lambda n: os.path.join(tmp, n)):
                self.assertEqual(runtime.get_engine_setting(), "ddm")
                with mock.patch.object(runtime, "detect_slssteam_flavor", lambda: "enter-the-wired"):
                    self.assertEqual(runtime.set_engine_setting("steam"),
                                     {"success": False, "error": "needs_slsteam_moon"})
                with mock.patch.object(runtime, "detect_slssteam_flavor", lambda: "slsteam-moon"):
                    self.assertTrue(runtime.set_engine_setting("steam")["success"])
                    self.assertEqual(runtime.current_engine(), "steam")
                with mock.patch.object(runtime, "detect_slssteam_flavor", lambda: "enter-the-wired"):
                    # Runtime swapped back: the saved choice no longer applies.
                    self.assertEqual(runtime.current_engine(), "ddm")
                self.assertFalse(runtime.set_engine_setting("bogus")["success"])


class FlatpakSteamTests(unittest.TestCase):
    def test_anatase_launcher_is_flatpak(self):
        launcher = '#!/usr/bin/bash\nexec /usr/bin/flatpak run org.anatase.Steam "$@"\n'
        self.assertTrue(runtime.classify_flatpak_steam(launcher, False))

    def test_flatpak_data_dir_is_flatpak(self):
        self.assertTrue(runtime.classify_flatpak_steam("", True))

    def test_native_launcher_is_not_flatpak(self):
        self.assertFalse(runtime.classify_flatpak_steam("#!/bin/bash\nexec ~/.local/share/Steam/steam.sh", False))


class AcfProgressTests(unittest.TestCase):
    def test_downloading(self):
        acf = '"AppState"\n{\n\t"StateFlags"\t\t"1026"\n\t"BytesToDownload"\t\t"2000"\n\t"BytesDownloaded"\t\t"500"\n}'
        p = runtime.acf_progress(acf)
        self.assertEqual((p["installed"], p["percent"], p["bytesDownloaded"]), (False, 25.0, 500))

    def test_installed(self):
        p = runtime.acf_progress('"StateFlags"\t\t"4"\n"BytesToDownload"\t\t"10"\n"BytesDownloaded"\t\t"10"')
        self.assertTrue(p["installed"])
        self.assertFalse(runtime.acf_progress("")["found"])


if __name__ == "__main__":
    unittest.main()
