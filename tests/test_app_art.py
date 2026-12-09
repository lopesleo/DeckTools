import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import app_art  # noqa: E402


class PickArtTests(unittest.TestCase):
    def test_hashed_layout(self):
        art = app_art.pick_art([
            "47d3/library_capsule.jpg",
            "6b4f/logo.png",
            "3553/library_hero.jpg",
            "3553/library_hero_blur.jpg",
            "da6f.jpg",
            "86cb/library_header.jpg",
        ])
        self.assertEqual(art, {
            "hero": "3553/library_hero.jpg",
            "logo": "6b4f/logo.png",
            "header": "86cb/library_header.jpg",
            "capsule": "47d3/library_capsule.jpg",
        })

    def test_loose_layout_prefers_best_names(self):
        art = app_art.pick_art(["header.jpg", "library_600x900.jpg", "header_brazilian.jpg"])
        self.assertEqual(art, {"header": "header.jpg", "capsule": "library_600x900.jpg"})

    def test_library_header_wins_over_header(self):
        self.assertEqual(app_art.pick_art(["header.jpg", "x/library_header.jpg"])["header"], "x/library_header.jpg")

    def test_ignores_deep_and_empty_paths(self):
        self.assertEqual(app_art.pick_art(["", "a/b/logo.png"]), {})


class GetAppArtTests(unittest.TestCase):
    def test_builds_loopback_urls_and_skips_missing(self):
        with tempfile.TemporaryDirectory() as root:
            app = os.path.join(root, "appcache", "librarycache", "620")
            os.makedirs(os.path.join(app, "abc"))
            open(os.path.join(app, "header.jpg"), "w").close()
            open(os.path.join(app, "abc", "logo.png"), "w").close()
            fake_paths = mock.MagicMock(find_steam_root=lambda: root)
            with mock.patch.dict(sys.modules, {"paths": fake_paths}):
                r = app_art.get_app_art([620, 999, "bad"])
        self.assertEqual(r["art"], {"620": {
            "header": "https://steamloopback.host/assets/620/header.jpg",
            "logo": "https://steamloopback.host/assets/620/abc/logo.png",
        }})


if __name__ == "__main__":
    unittest.main()
