import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import manifest_pins  # noqa: E402
import paths  # noqa: E402
import runtime_migration as rm  # noqa: E402
import slssteam_config as sc  # noqa: E402

CONFIG = ("PlayNotOwnedGames: yes\nAdditionalApps:\n  - 10\n  - 20\n"
          "DlcData:\n  10:\n    11: \"DLC\"\nNotifications: no\n")


class YamlHelperTests(unittest.TestCase):
    def test_scalar_keeps_lists(self):
        out = sc.set_top_level_scalar(CONFIG, "PlayNotOwnedGames", False)
        self.assertIn("PlayNotOwnedGames: no\n", out)
        self.assertIn("  - 20\n", out)
        self.assertIn('    11: "DLC"\n', out)
        self.assertTrue(sc.set_top_level_scalar("", "X", 1).endswith("X: 1\n"))

    def test_blocks(self):
        self.assertEqual(sc.top_level_block(CONFIG, "AdditionalApps"), "  - 10\n  - 20\n")
        out = sc.replace_top_level_block(CONFIG, "ManifestPins", "ManifestPins:\n  1: {}\n")
        self.assertTrue(out.endswith("ManifestPins:\n  1: {}\n"))
        out2 = sc.replace_top_level_block(out, "ManifestPins", "")
        self.assertEqual(out2, CONFIG)


class PinTests(unittest.TestCase):
    def test_roundtrip(self):
        pins = {1245620: {"locked": True, "depots": {1245621: "7187163469349553917", 1245622: "5"}}}
        block = manifest_pins.emit_pins(pins)
        self.assertIn('      1245621: "7187163469349553917"', block)
        body = sc.top_level_block(block, "ManifestPins")
        self.assertEqual(manifest_pins.parse_pins(body), pins)
        self.assertEqual(manifest_pins.emit_pins({}), "")

    def test_parse_skips_junk(self):
        body = '  abc:\n    locked: true\n  5:\n    depots:\n      6: "x"\n      7: "0"\n  8:\n    locked: yes\n'
        self.assertEqual(manifest_pins.parse_pins(body), {8: {"locked": True, "depots": {}}})

    def test_archived_versions(self):
        names = ["1_30.manifest", "1_4.manifest", "2_9.manifest", "1_4.manifest", "junk", "3_1.manifest"]
        self.assertEqual(manifest_pins.archived_versions(names, [1, 2]), {1: ["4", "30"], 2: ["9"]})

    def test_set_and_purge(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = os.path.join(tmp, "SLSsteam")
            os.makedirs(os.path.join(cfg_dir, "manifests"))
            cfg = os.path.join(cfg_dir, "config.yaml")
            with open(cfg, "w") as fh:
                fh.write(CONFIG)
            for name in ("11_1.manifest", "11_2.manifest", "99_1.manifest"):
                open(os.path.join(cfg_dir, "manifests", name), "w").close()
            with mock.patch.object(manifest_pins, "get_slssteam_config_path", lambda: cfg), \
                    mock.patch.object(manifest_pins, "get_slssteam_config_dir", lambda: cfg_dir), \
                    mock.patch.object(sc, "get_slssteam_config_path", lambda: cfg), \
                    mock.patch.object(manifest_pins, "find_steam_root", lambda: None), \
                    mock.patch.object(manifest_pins, "_app_depots", lambda appid: [11]):
                r = manifest_pins.set_pin(10, 11, "2", True)
                self.assertTrue(r["locked"])
                self.assertEqual(r["depots"], [{"depot": 11, "versions": ["1", "2"], "pinned": "2"}])
                with open(cfg) as fh:
                    text = fh.read()
                self.assertIn("  - 20\n", text)
                self.assertIn('      11: "2"', text)
                self.assertFalse(manifest_pins.set_pin(10, 11, "x", True)["success"])
                purged = manifest_pins.purge_app(10)
                self.assertEqual(purged["manifestsRemoved"], 2)
                with open(cfg) as fh:
                    self.assertNotIn("ManifestPins", fh.read())
                self.assertEqual(os.listdir(os.path.join(cfg_dir, "manifests")), ["99_1.manifest"])


class MigrationPureTests(unittest.TestCase):
    RELEASE = {"tag_name": "v3.0", "assets": [
        {"name": "slsteam-moon-linux-3.0-lumen.zip",
         "browser_download_url": "https://github.com/swwayps/slsteam-moon/releases/download/v3.0/slsteam-moon-linux-3.0-lumen.zip"},
        {"name": "slsteam-moon-linux-3.0-lumen.zip.sha256",
         "browser_download_url": "https://github.com/swwayps/slsteam-moon/releases/download/v3.0/slsteam-moon-linux-3.0-lumen.zip.sha256"},
    ]}

    def test_assets(self):
        a = rm.pick_assets(self.RELEASE)
        self.assertEqual(a["tag"], "v3.0")
        self.assertTrue(a["sha256"].endswith(".sha256"))
        evil = {"assets": [dict(x, browser_download_url="https://evil.example/" + x["name"])
                           for x in self.RELEASE["assets"]]}
        self.assertIsNone(rm.pick_assets(evil))
        self.assertIsNone(rm.pick_assets({"assets": self.RELEASE["assets"][:1]}))

    def test_checksum_and_members(self):
        digest = "f65d3798576d9b21b5516ca1827a846b0b80227aa911470ee2a675b218ef707c"
        self.assertEqual(rm.expected_sha256(f"{digest.upper()}  file.zip\n"), digest)
        self.assertEqual(rm.expected_sha256("nope"), "")
        self.assertTrue(rm.safe_members(["a/setup.sh", "a/bin/x.so"]))
        self.assertFalse(rm.safe_members(["../x"]))
        self.assertFalse(rm.safe_members(["/etc/x"]))


class InjectionTests(unittest.TestCase):
    def test_strip(self):
        sls = os.path.join("/h", "SLSsteam")
        content = f"#!/bin/sh\nexport LD_AUDIT={os.path.join(sls, 'SLSsteam.so')}\nexec steam\n"
        self.assertEqual(paths._strip_injection(content, sls), "#!/bin/sh\nexec steam\n")

    def test_no_double_injection_on_moon(self):
        with mock.patch.object(paths, "check_slssteam_installed", lambda: True), \
                mock.patch("runtime.detect_slssteam_flavor", lambda: "slsteam-moon"), \
                mock.patch.object(paths, "_patch_usr_bin_steam") as patch:
            r = paths.verify_slssteam_injected()
        self.assertTrue(r["already_ok"])
        patch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
