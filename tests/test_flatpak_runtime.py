"""slsteam-moon under a Flatpak Steam: override editing and build detection."""

import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import flatpak_runtime as fr  # noqa: E402

LIB = "/home/u/.local/share/SLSsteam/SLSsteam.so"


class AppIdTests(unittest.TestCase):
    def test_anatase_launcher(self):
        launcher = '#!/usr/bin/bash\nexec /usr/bin/flatpak run org.anatase.Steam "$@"\n'
        self.assertEqual(fr.app_id_from_launcher(launcher), "org.anatase.Steam")

    def test_launcher_with_flags(self):
        self.assertEqual(fr.app_id_from_launcher("flatpak run --branch=stable com.valvesoftware.Steam"),
                         "com.valvesoftware.Steam")

    def test_native_launcher(self):
        self.assertEqual(fr.app_id_from_launcher("exec ~/.local/share/Steam/steam.sh"), "")

    def test_falls_back_to_var_app(self):
        self.assertEqual(fr.pick_app_id("", ["com.brave.Browser", "com.valvesoftware.Steam"]),
                         "com.valvesoftware.Steam")
        self.assertEqual(fr.pick_app_id("", ["com.brave.Browser"]), "")


class OverrideTests(unittest.TestCase):
    def test_adds_to_empty(self):
        text = fr.override_with_audit("", LIB)
        self.assertEqual(text, f"[Environment]\nLD_AUDIT={LIB}\n")
        self.assertEqual(fr.audit_in_override(text), LIB)

    def test_keeps_other_settings_and_replaces_old_audit(self):
        before = "[Context]\nfilesystems=/mnt;\n\n[Environment]\nFOO=1\nLD_AUDIT=/old.so\n"
        after = fr.override_with_audit(before, LIB)
        self.assertIn("filesystems=/mnt;", after)
        self.assertIn("FOO=1", after)
        self.assertNotIn("/old.so", after)
        self.assertEqual(fr.audit_in_override(after), LIB)

    def test_remove_keeps_the_rest(self):
        before = f"[Context]\nfilesystems=/mnt;\n\n[Environment]\nLD_AUDIT={LIB}\n"
        self.assertEqual(fr.override_without_audit(before), "[Context]\nfilesystems=/mnt;\n")
        self.assertEqual(fr.override_without_audit(f"[Environment]\nLD_AUDIT={LIB}\n"), "")

    def test_never_writes_container(self):
        self.assertNotIn("container", fr.override_with_audit("", LIB))


class BuildTests(unittest.TestCase):
    def test_markers(self):
        self.assertTrue(fr.build_supports_flatpak(b"..PRESSURE_VESSEL_RUNTIME.."))
        self.assertFalse(fr.build_supports_flatpak(b"container pressure-vessel"))
        self.assertTrue(fr.build_is_moon(b"x slsteam-moon y"))

    def test_scan_finds_marker_across_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "SLSsteam.so")
            with open(path, "wb") as fh:
                fh.write(b"\0" * ((1 << 20) - 10) + b"PRESSURE_VESSEL_RUNTIME" + b"\0slsteam-moon")
            self.assertEqual(fr.scan_library(path), {"moon": True, "flatpak": True})


class InstallKeepsFlatpakBuildTests(unittest.TestCase):
    def test_release_without_flatpak_support_does_not_replace_a_build_with_it(self):
        import runtime_migration as rm
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as work:
            sls = os.path.join(home, ".local", "share", "SLSsteam")
            os.makedirs(sls)
            with open(os.path.join(sls, "SLSsteam.so"), "wb") as fh:
                fh.write(b"slsteam-moon PRESSURE_VESSEL_RUNTIME patched")
            os.makedirs(os.path.join(work, "bin"))
            with open(os.path.join(work, "bin", "SLSsteam.so"), "wb") as fh:
                fh.write(b"slsteam-moon official")
            with open(os.path.join(work, "bin", "pattern-refresh"), "wb") as fh:
                fh.write(b"new helper")
            user_path = lambda rel="": os.path.join(home, rel) if rel else home
            with mock.patch.object(rm, "user_path", user_path), \
                    mock.patch.object(fr, "user_path", user_path), \
                    mock.patch.object(fr, "find_app_id", lambda: "org.anatase.Steam"), \
                    mock.patch.object(fr, "refresh_patterns", lambda *a, **k: True), \
                    mock.patch.object(fr, "subprocess"), mock.patch.object(rm, "_chown_tree"):
                state = {}
                build = rm._install_flatpak(work, state)
                expected = fr.library_path()
            with open(os.path.join(sls, "SLSsteam.so"), "rb") as fh:
                self.assertIn(b"patched", fh.read())
            with open(os.path.join(sls, "pattern-refresh"), "rb") as fh:
                self.assertEqual(fh.read(), b"new helper")
            self.assertTrue(build["flatpak"])
            with open(os.path.join(home, ".local/share/flatpak/overrides/org.anatase.Steam")) as fh:
                self.assertEqual(fr.audit_in_override(fh.read()), expected)
            self.assertEqual(state["mode"], "flatpak")


if __name__ == "__main__":
    unittest.main()
