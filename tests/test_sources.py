"""Tests for backend/sources.py.

Run from the repository root:  python -m unittest discover -s tests
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import sources  # noqa: E402
from sources import SourceEditError  # noqa: E402

HUBCAP = {"name": "Hubcap", "enabled": True,
          "url": "https://hubcapmanifest.com/api/v1/manifest/<appid>?api_key=SECRET"}
HUBCAP_NOKEY = {"name": "Hubcap", "enabled": True,
                "url": "https://hubcapmanifest.com/api/v1/manifest/<appid>?api_key="}
RYUU_COOKIE = {"name": "Forced Ryu (Cookie)", "enabled": True,
               "url": "https://generator.ryuu.lol/download?appid=<appid>&file_type=manifest"}
RYUU = {"name": "Ryuu", "enabled": True, "url": "http://167.235.229.108/<appid>"}
CUSTOM = {"name": "Mine", "enabled": False, "custom": True,
          "url": "https://example.com/<appid>.zip"}


class IdentityTests(unittest.TestCase):
    def test_builtin_ids(self):
        self.assertEqual(sources.builtin_id(HUBCAP), "hubcap")
        self.assertEqual(sources.builtin_id(RYUU_COOKIE), "ryuu_cookie")
        self.assertEqual(sources.builtin_id(RYUU), "ryuu")
        self.assertEqual(sources.builtin_id(CUSTOM), "")

    def test_custom_flag_wins_over_url(self):
        fake = {"custom": True, "url": "https://hubcapmanifest.com/x/<appid>"}
        self.assertEqual(sources.builtin_id(fake), "")

    def test_hubcap_key(self):
        self.assertEqual(sources.hubcap_key(HUBCAP), "SECRET")
        self.assertEqual(sources.hubcap_key(HUBCAP_NOKEY), "")
        self.assertEqual(sources.hubcap_key(RYUU), "")

    def test_locks(self):
        self.assertEqual(sources.credential_lock(HUBCAP_NOKEY, True), "missing_key")
        self.assertEqual(sources.credential_lock(HUBCAP, False), "")
        self.assertEqual(sources.credential_lock(RYUU_COOKIE, False), "missing_cookie")
        self.assertEqual(sources.credential_lock(RYUU_COOKIE, True), "")
        self.assertEqual(sources.credential_lock(RYUU, False), "")

    def test_redact(self):
        self.assertNotIn("SECRET", sources.redact_url(HUBCAP["url"]))
        self.assertEqual(
            sources.redact_url("https://x.com/d?auth=abc&appid=<appid>"),
            "https://x.com/d?auth=***&appid=<appid>")


class ClassifyTests(unittest.TestCase):
    def test_probe(self):
        self.assertEqual(sources.classify_probe(RYUU, 200), "available")
        self.assertEqual(sources.classify_probe(RYUU, 206), "available")
        self.assertEqual(sources.classify_probe(RYUU, 404), "missing")
        self.assertEqual(sources.classify_probe(RYUU, 401), "unauthorized")
        self.assertEqual(sources.classify_probe(RYUU, 429), "rate_limited")
        self.assertEqual(sources.classify_probe(RYUU, 500), "error")
        self.assertEqual(sources.classify_probe(RYUU, None), "error")

    def test_probe_honours_custom_codes(self):
        api = dict(RYUU, success_code=201, unavailable_code=410)
        self.assertEqual(sources.classify_probe(api, 201), "available")
        self.assertEqual(sources.classify_probe(api, 410), "missing")
        self.assertEqual(sources.classify_probe(api, 404), "error")

    def test_limits(self):
        self.assertEqual(sources.classify_limit(429, "daily limit reached"), "rate_limited")
        self.assertEqual(sources.classify_limit(
            403, '{"daily_usage": 25, "daily_limit": 25}'), "daily_limit")
        self.assertEqual(sources.classify_limit(
            403, '{"daily_usage": 3, "daily_limit": 25}'), "")
        self.assertEqual(sources.classify_limit(403, "Daily download limit exceeded"), "daily_limit")
        self.assertEqual(sources.classify_limit(503, "Too many requests"), "rate_limited")
        self.assertEqual(sources.classify_limit(403, "Your quota has been exhausted"), "quota_exhausted")
        self.assertEqual(sources.classify_limit(404, "not found"), "")


class EditTests(unittest.TestCase):
    def setUp(self):
        self.apis = [HUBCAP, RYUU, CUSTOM]

    def assertEditError(self, code, fn, *args):
        with self.assertRaises(SourceEditError) as ctx:
            fn(*args)
        self.assertEqual(str(ctx.exception), code)

    def test_url_validation(self):
        self.assertEqual(sources.validate_source_url(" https://a.com/<appid> "),
                         "https://a.com/<appid>")
        self.assertEqual(sources.validate_source_url("http://1.2.3.4/<appid>"),
                         "http://1.2.3.4/<appid>")
        self.assertEditError("url_scheme", sources.validate_source_url, "file:///etc/<appid>")
        self.assertEditError("url_no_appid", sources.validate_source_url, "https://a.com/x")
        self.assertEditError("url_invalid", sources.validate_source_url,
                             "https://user@evil.com/<appid>")
        self.assertEditError("url_invalid", sources.validate_source_url,
                             "https://a.com/<appid>\r\nX: y")
        self.assertEditError("url_required", sources.validate_source_url, "")

    def test_add(self):
        result = sources.add_custom(self.apis, "  New   one ", "https://n.com/<appid>", "", 410)
        self.assertEqual(len(result), 4)
        self.assertEqual(result[-1]["name"], "New one")
        self.assertEqual(result[-1]["success_code"], 200)
        self.assertEqual(result[-1]["unavailable_code"], 410)
        self.assertTrue(result[-1]["custom"])
        self.assertEqual(len(self.apis), 3, "input must not be mutated")

    def test_add_rejects_duplicate_name_and_bad_code(self):
        self.assertEditError("name_taken", sources.add_custom, self.apis, "ryuu",
                             "https://n.com/<appid>")
        self.assertEditError("code_invalid", sources.add_custom, self.apis, "X",
                             "https://n.com/<appid>", 42)

    def test_toggle_and_rename(self):
        result = sources.set_enabled(self.apis, 2, True)
        self.assertTrue(result[2]["enabled"])
        self.assertFalse(self.apis[2]["enabled"])
        renamed = sources.rename(self.apis, 0, "Sadie")
        self.assertEqual(renamed[0]["name"], "Sadie")
        self.assertEditError("name_taken", sources.rename, self.apis, 0, "Mine")
        self.assertEditError("index_invalid", sources.rename, self.apis, 9, "X")

    def test_remove(self):
        self.assertEqual(len(sources.remove(self.apis, 2)), 2)
        self.assertEditError("builtin_not_removable", sources.remove, self.apis, 0)

    def test_reorder(self):
        result = sources.reorder(self.apis, [2, 0, 1])
        self.assertEqual([a["name"] for a in result], ["Mine", "Hubcap", "Ryuu"])
        self.assertEditError("order_invalid", sources.reorder, self.apis, [0, 0, 1])
        self.assertEditError("order_invalid", sources.reorder, self.apis, [0, 1])
        self.assertEditError("order_invalid", sources.reorder, self.apis, ["a"])

    def test_refresh_keeps_user_edits(self):
        old = [
            dict(RYUU, enabled=False, name="My Ryuu"),
            CUSTOM,
            HUBCAP,
            {"name": "Retired", "enabled": True, "url": "https://twentytwocloud.com/x?appid=<appid>"},
        ]
        new = [
            HUBCAP_NOKEY,
            dict(RYUU, url="http://167.235.229.108/<appid>?v=2"),
            {"name": "Sushi", "enabled": True,
             "url": "https://raw.githubusercontent.com/sushi-dev55-alt/repo/<appid>.zip"},
        ]
        merged = sources.merge_refreshed(old, new)
        self.assertEqual([a["name"] for a in merged], ["My Ryuu", "Mine", "Hubcap", "Sushi"])
        self.assertFalse(merged[0]["enabled"])
        self.assertTrue(merged[0]["url"].endswith("?v=2"), "upstream URL wins for built-ins")
        self.assertEqual(sources.hubcap_key(merged[2]), "SECRET")
        self.assertTrue(merged[1]["custom"])

    def test_refresh_into_empty_catalog(self):
        merged = sources.merge_refreshed([], [HUBCAP_NOKEY, RYUU])
        self.assertEqual(len(merged), 2)

    def test_describe_hides_secrets(self):
        described = sources.describe([HUBCAP_NOKEY, HUBCAP, CUSTOM], has_ryuu_cookie=False)
        self.assertEqual(described[0]["lockReason"], "missing_key")
        self.assertNotIn("SECRET", described[1]["url"])
        self.assertTrue(described[2]["custom"])
        self.assertEqual([d["index"] for d in described], [0, 1, 2])


if __name__ == "__main__":
    unittest.main()
