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

    def test_flatpak_override_counts_as_moon(self):
        self.assertEqual(runtime.classify_flavor("", "", True, flatpak_moon=True), "slsteam-moon")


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
