import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import proton  # noqa: E402

CONFIG_VDF = '''"InstallConfigStore"
{
	"Software"
	{
		"Valve"
		{
			"Steam"
			{
				"CompatToolMapping"
				{
					"285900"
					{
						"name"		"proton_9"
						"config"		""
						"priority"		"250"
					}
					"5900"
					{
						"name"		""
						"config"		""
						"priority"		"250"
					}
					"440"
					{
						"name"		"steamlinuxruntime_sniper"
					}
					"620"
					{
						"name"		"GE-Proton9-20"
					}
				}
			}
		}
	}
}
'''

LOCALCONFIG = '''"UserLocalConfigStore"
{
	"Software"
	{
		"Valve"
		{
			"Steam"
			{
				"apps"
				{
					"620"
					{
						"LastPlayed"		"1"
						"LaunchOptions"		"mangohud %command% -novid \\"x\\""
					}
					"730"
					{
						"LastPlayed"		"2"
					}
				}
			}
		}
	}
}
'''


class CompatToolTests(unittest.TestCase):
    def test_anchored_match(self):
        self.assertEqual(proton.tool_for_app(CONFIG_VDF, 5900), "")
        self.assertEqual(proton.tool_for_app(CONFIG_VDF, 285900), "proton_9")

    def test_missing_app(self):
        self.assertIsNone(proton.tool_for_app(CONFIG_VDF, 12345))
        self.assertIsNone(proton.tool_for_app("", 1))
        self.assertIsNone(proton.tool_for_app(CONFIG_VDF, "abc"))

    def test_is_proton_name(self):
        self.assertTrue(proton.is_proton_name("proton_9"))
        self.assertTrue(proton.is_proton_name("GE-Proton9-20"))
        self.assertFalse(proton.is_proton_name("steamlinuxruntime_sniper"))
        self.assertFalse(proton.is_proton_name(""))
        self.assertFalse(proton.is_proton_name(None))

    def test_readers(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "config"))
            with open(os.path.join(root, "config", "config.vdf"), "w") as f:
                f.write(CONFIG_VDF)
            os.makedirs(os.path.join(root, "userdata", "1234", "config"))
            with open(os.path.join(root, "userdata", "1234", "config", "localconfig.vdf"), "w") as f:
                f.write(LOCALCONFIG)
            self.assertTrue(proton.is_proton_forced(root, 620))
            self.assertFalse(proton.is_proton_forced(root, 440))
            self.assertFalse(proton.is_proton_forced(root, 5900))
            self.assertEqual(proton.read_launch_options(root, 620), 'mangohud %command% -novid "x"')
            self.assertEqual(proton.read_launch_options(root, 730), "")
        self.assertFalse(proton.is_proton_forced("", 620))


class LaunchOptionTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(proton.launch_options_for_app(LOCALCONFIG, 620), 'mangohud %command% -novid "x"')
        self.assertEqual(proton.launch_options_for_app(LOCALCONFIG, 999), "")

    def test_overrides_only_for_builtins(self):
        self.assertEqual(proton.build_dll_overrides(["steam_api64.dll", "OnlineFix64.dll"]), "")
        self.assertEqual(proton.build_dll_overrides(["bin/winmm.dll", "WINMM.dll", "d3dcompiler_47.dll", "x.txt"]),
                         'WINEDLLOVERRIDES="winmm=n,b;d3dcompiler_47=n,b"')

    def test_merge_idempotent_and_first(self):
        ov = 'WINEDLLOVERRIDES="winmm=n,b"'
        once = proton.merge_overrides("mangohud %command%", ov)
        self.assertEqual(once, 'WINEDLLOVERRIDES="winmm=n,b" mangohud %command%')
        self.assertEqual(proton.merge_overrides(once, ov), once)
        self.assertEqual(proton.merge_overrides("", ov), ov + " %command%")
        self.assertEqual(proton.merge_overrides("-novid", ov), ov + " -novid %command%")
        self.assertEqual(proton.merge_overrides("%command% %command%", ov), ov + " %command%")

    def test_remove_overrides(self):
        self.assertEqual(proton.remove_overrides('WINEDLLOVERRIDES="winmm=n,b" %command%'), "")
        self.assertEqual(proton.remove_overrides("WINEDLLOVERRIDES=a=n gamemoderun %command%"), "gamemoderun %command%")

    def test_launcher_pick(self):
        self.assertEqual(proton.pick_launcher(["a/b/Game_Launcher.exe", "x_launcher.exe"]), "x_launcher.exe")
        self.assertEqual(proton.pick_launcher(["sub/Launcher.exe", "z_launcher.exe"]), "sub/Launcher.exe")
        self.assertIsNone(proton.pick_launcher(["game.exe"]))

    def test_redirect_roundtrip(self):
        merged = proton.merge_redirect("mangohud %command%", "Launcher.exe")
        self.assertTrue(merged.startswith("mangohud bash -c"))
        self.assertIn('$PWD/Launcher.exe', merged)
        self.assertEqual(proton.merge_redirect(merged, "Launcher.exe"), merged)
        self.assertEqual(proton.remove_redirect(merged), "mangohud %command%")
        self.assertEqual(proton.build_redirect("../evil.exe"), "")
        self.assertEqual(proton.build_redirect("/abs.exe"), "")

    def test_fix_and_clear(self):
        opts = proton.fix_launch_options("gamemoderun %command%", ["winmm.dll"], ["Launcher.exe"])
        self.assertTrue(opts.startswith('WINEDLLOVERRIDES="winmm=n,b" gamemoderun bash -c'))
        self.assertEqual(proton.fix_launch_options(opts, ["winmm.dll"], ["Launcher.exe"]), opts)
        self.assertEqual(proton.clear_fix_launch_options(opts), "gamemoderun %command%")
        self.assertEqual(proton.clear_fix_launch_options(
            proton.fix_launch_options("", ["winmm.dll"], [])), "")


if __name__ == "__main__":
    unittest.main()
