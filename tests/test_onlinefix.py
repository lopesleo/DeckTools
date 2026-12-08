import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import onlinefix as of  # noqa: E402

RU = "%D0%BF%D0%BE%20%D1%81%D0%B5%D1%82%D0%B8"  # "по сети"

HTML = f"""<pre><a href="../">../</a>
<a href="Gang%20Beasts%20{RU}%20-%20GangBeasts_Fix_Repair_Steam_Generic.rar">x</a>
<a href="Age%20of%20Mythology%20Extended%20Edition%20{RU}%20-%20AoMEE_Fix_Repair_Steam_Generic.rar">x</a>
<a href="100%25%20Orange%20Juice%20{RU}%20-%20100OJ_Fix_Repair_Steam_Generic.rar">x</a>
<a href="readme.txt">readme.txt</a>
</pre>"""

HTML2 = f"""<pre>
<a href="Aliens%20Vs.%20Ghosts%20Online%20-%20AliensVsGhosts_Fix_Repair_Steam_Generic.rar">x</a>
<a href="Worms%20Reloaded%20-%20WR_Fix_Repair_Steam_Generic.rar">x</a>
<a href="CURE%20-%20A%20Hospital%20Simulator%20{RU}%20-%20CURE_Fix_Repair_Steam_Generic.rar">x</a>
</pre>"""

GTA_HTML = f"""<pre>
<a href="GTA%20V%20Legacy%20{RU}%20-%20GTAVLegacy_Fix_Repair_Steam_Generic.rar">x</a>
<a href="GTA%20SA%20DE%20{RU}%20-%20GTASADE_Fix_Repair_Steam_Generic.rar">x</a>
<a href="GTA%20Vice%20DE%20{RU}%20-%20GTAViceDE_Fix_Repair_Steam_Generic.rar">x</a>
<a href="GTA%20III%20DE%20{RU}%20-%20GTA3DE_Fix_Repair_Steam_Generic.rar">x</a>
<a href="GTA%20Trilogy%20DE%20{RU}%20-%20GTATrilogyDE_Fix_Repair_Steam_Generic.rar">x</a>
</pre>"""


class NormalizeTests(unittest.TestCase):
    def test_decode(self):
        self.assertEqual(of.url_decode("Gang%20Beasts"), "Gang Beasts")
        self.assertEqual(of.url_decode("100%25"), "100%")

    def test_punctuation_case_trademark(self):
        self.assertEqual(of.normalize("100% Orange Juice"), of.normalize("100 orange juice"))
        self.assertEqual(of.normalize("Age of Mythology: Extended Edition"),
                         of.normalize("Age of Mythology Extended Edition"))
        self.assertEqual(of.normalize("Gang Beasts™"), of.normalize("Gang Beasts"))
        self.assertNotEqual(of.normalize("Aragami 2"), of.normalize("Aragami"))


class IndexTests(unittest.TestCase):
    def test_parse_skips_non_rar_and_keeps_encoded_href(self):
        entries = of.parse_index(HTML)
        self.assertEqual(len(entries), 3)
        names = {e["name"]: e["href"] for e in entries}
        self.assertIn("Gang Beasts", names)
        self.assertIn("100% Orange Juice", names)
        self.assertTrue(names["Gang Beasts"].startswith("Gang%20Beasts"))

    def test_find(self):
        self.assertIn("GangBeasts_Fix_Repair", of.find_fix(HTML, "Gang Beasts")["href"])
        self.assertIn("AoMEE_Fix_Repair", of.find_fix(HTML, "Age of Mythology: Extended Edition")["href"])
        self.assertIn("100OJ_Fix_Repair", of.find_fix(HTML, "100% Orange Juice")["href"])
        self.assertIsNone(of.find_fix(HTML, "Half-Life 3"))
        self.assertIsNone(of.find_fix(HTML, ""))

    def test_separator_variants(self):
        names = {e["name"] for e in of.parse_index(HTML2)}
        self.assertEqual(names, {"Aliens Vs. Ghosts", "Worms Reloaded", "CURE - A Hospital Simulator"})
        self.assertIsNotNone(of.find_fix(HTML2, "CURE - A Hospital Simulator"))

    def test_gta_aliases(self):
        for title in ("Grand Theft Auto V Legacy",
                      "Grand Theft Auto: San Andreas – The Definitive Edition",
                      "Grand Theft Auto: Vice City – The Definitive Edition",
                      "Grand Theft Auto III – The Definitive Edition",
                      "Grand Theft Auto: The Trilogy – The Definitive Edition"):
            self.assertIsNotNone(of.find_fix(GTA_HTML, title), title)
        self.assertNotEqual(of.normalize("GTA III"), of.normalize("GTA III DE"))

    def test_fix_url(self):
        self.assertEqual(of.fix_url({"href": "a%20b.rar"}), "https://api.perondepot.xyz/all/a%20b.rar")


class FetchIndexTests(unittest.TestCase):
    def run_fetch(self, responses, cached=None, clock=None):
        state = {"gets": 0, "written": None, "timeouts": []}
        clock = clock or [1000.0]

        async def get(url, timeout):
            state["timeouts"].append(timeout)
            reply = responses[min(state["gets"], len(responses) - 1)]
            state["gets"] += 1
            clock[0] += reply[2] if len(reply) > 2 else 0
            if reply[0] == "raise":
                raise OSError("down")
            return reply[0], reply[1]

        def write(body):
            state["written"] = body

        result = asyncio.run(of.fetch_index(get, lambda: cached, write, now=lambda: clock[0]))
        return result, state

    def test_cold_cache_fetches_and_caches(self):
        (body, origin), state = self.run_fetch([(200, "INDEX")])
        self.assertEqual((body, origin), ("INDEX", "network"))
        self.assertEqual(state["written"], "INDEX")
        self.assertEqual(state["timeouts"], [of.INDEX_TIMEOUT])

    def test_fresh_cache_skips_network(self):
        (body, origin), state = self.run_fetch([(200, "NEW")], cached={"body": "OLD", "at": 900.0})
        self.assertEqual((body, origin, state["gets"]), ("OLD", "cache", 0))

    def test_expired_cache_refetches(self):
        (body, origin), state = self.run_fetch([(200, "NEW")], cached={"body": "OLD", "at": 0.0})
        self.assertEqual((body, origin, state["gets"]), ("NEW", "network", 1))

    def test_dead_mirror_stops_at_budget_and_uses_stale(self):
        (body, origin), state = self.run_fetch([("raise", "", 7)], cached={"body": "OLD", "at": 0.0})
        self.assertEqual((body, origin), ("OLD", "stale"))
        self.assertLessEqual(state["gets"], 2)

    def test_instant_failures_are_capped(self):
        (body, origin), state = self.run_fetch([(500, "")])
        self.assertEqual((body, origin), (None, "unavailable"))
        self.assertEqual(state["gets"], 3)
        self.assertIsNone(state["written"])

    def test_transient_failure_is_retried(self):
        (body, origin), state = self.run_fetch([(503, ""), (200, "INDEX")])
        self.assertEqual((body, origin, state["gets"]), ("INDEX", "network", 2))


if __name__ == "__main__":
    unittest.main()
