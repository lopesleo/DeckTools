"""I/O-level tests for the source catalog and the availability probe.

Uses a temporary data directory and a fake HTTP client: no network, nothing
written inside the repository.

Run from the repository root:  python -m unittest discover -s tests
"""

import asyncio
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import api_manifest  # noqa: E402
import downloads  # noqa: E402

HUBCAP_URL = "https://hubcapmanifest.com/api/v1/manifest/<appid>?api_key=SECRET"
CATALOG = {"api_list": [
    {"name": "Hubcap", "url": HUBCAP_URL, "success_code": 200,
     "unavailable_code": 404, "enabled": True},
    {"name": "Ryuu", "url": "http://167.235.229.108/<appid>", "success_code": 200,
     "unavailable_code": 404, "enabled": True},
    {"name": "Forced Ryu (Cookie)",
     "url": "https://generator.ryuu.lol/download?appid=<appid>&file_type=manifest",
     "success_code": 200, "unavailable_code": 404, "enabled": True},
    {"name": "Off", "url": "https://off.example/<appid>", "success_code": 200,
     "unavailable_code": 404, "enabled": False},
]}


class _Response:
    def __init__(self, status, payload=None):
        self.status_code = status
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)

    @property
    def text(self):
        return json.dumps(self._payload)


class _Stream:
    def __init__(self, status):
        self.status_code = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class FakeClient:
    """Answers by URL substring; records what was requested."""

    def __init__(self, routes):
        self.routes = routes
        self.requests = []

    def _status(self, url):
        for fragment, status in self.routes.items():
            if fragment in url:
                return status
        return 500

    def stream(self, method, url, headers=None, **_):
        self.requests.append((url, dict(headers or {})))
        return _Stream(self._status(url))

    async def get(self, url, headers=None, **_):
        self.requests.append((url, dict(headers or {})))
        status = self._status(url)
        return status if isinstance(status, _Response) else _Response(status)


class CatalogTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = lambda name: os.path.join(self.tmp.name, name)
        with open(self.data("api.json"), "w", encoding="utf-8") as handle:
            json.dump(CATALOG, handle)
        self.cookie = ""
        self.patches = [
            mock.patch.object(api_manifest, "data_path", self.data),
            mock.patch.object(api_manifest, "load_ryu_cookie", lambda: self.cookie),
            mock.patch.object(downloads, "load_ryu_cookie", lambda: self.cookie),
            mock.patch.object(downloads, "load_api_manifest", api_manifest.load_api_manifest),
        ]
        for patch in self.patches:
            patch.start()
        downloads.clear_availability_cache()

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        self.tmp.cleanup()

    def stored(self):
        with open(self.data("api.json"), encoding="utf-8") as handle:
            return json.load(handle)["api_list"]


class CatalogEditTests(CatalogTestCase):
    def test_list_has_locks_and_no_secrets(self):
        result = api_manifest.get_all_apis()
        self.assertTrue(result["success"])
        self.assertEqual(len(result["apis"]), 4)
        self.assertNotIn("SECRET", json.dumps(result))
        self.assertEqual(result["apis"][2]["lockReason"], "missing_cookie")

    def test_edits_are_persisted(self):
        self.assertTrue(api_manifest.add_custom_api("Mine", "https://m.example/<appid>")["success"])
        self.assertTrue(api_manifest.toggle_api(1, False)["success"])
        self.assertTrue(api_manifest.reorder_apis([4, 0, 1, 2, 3])["success"])
        stored = self.stored()
        self.assertEqual(stored[0]["name"], "Mine")
        self.assertFalse(stored[2]["enabled"])
        self.assertEqual(stored[1]["url"], HUBCAP_URL, "key must survive edits")
        self.assertFalse(os.path.exists(self.data("api.json.tmp")))

    def test_rejected_edit_leaves_file_alone(self):
        before = self.stored()
        result = api_manifest.remove_api(0)
        self.assertEqual(result, {"success": False, "error": "builtin_not_removable"})
        self.assertEqual(self.stored(), before)

    def test_refresh_keeps_key_and_custom_sources(self):
        api_manifest.add_custom_api("Mine", "https://m.example/<appid>")
        api_manifest.toggle_api(1, False)
        upstream = {"api_list": [
            {"name": "Hubcap", "url": "https://hubcapmanifest.com/api/v1/manifest/<appid>?api_key=",
             "success_code": 200, "unavailable_code": 404, "enabled": True},
            {"name": "Ryuu", "url": "http://167.235.229.108/<appid>",
             "success_code": 200, "unavailable_code": 404, "enabled": True},
        ]}
        client = FakeClient({"raw.githubusercontent.com": _Response(200, upstream)})

        async def fake_ensure(*_):
            return client

        with mock.patch.object(api_manifest, "ensure_http_client", fake_ensure):
            result = asyncio.run(api_manifest.fetch_free_apis_now())
        self.assertTrue(result["success"], result)
        stored = self.stored()
        self.assertEqual([a["name"] for a in stored], ["Hubcap", "Ryuu", "Mine"])
        self.assertEqual(stored[0]["url"], HUBCAP_URL)
        self.assertFalse(stored[1]["enabled"])


class AvailabilityTests(CatalogTestCase):
    def run_check(self, client, force=False):
        async def fake_ensure(*_):
            return client

        with mock.patch.object(downloads, "ensure_http_client", fake_ensure):
            return asyncio.run(downloads.check_apis_for_app(10, force))

    def test_probe_statuses_and_locks(self):
        client = FakeClient({"hubcapmanifest.com": 206, "167.235.229.108": 404})
        result = self.run_check(client)
        by_name = {a["name"]: a for a in result["apis"]}
        self.assertEqual(by_name["Hubcap"]["status"], "available")
        self.assertEqual(by_name["Ryuu"]["status"], "missing")
        self.assertEqual(by_name["Forced Ryu (Cookie)"]["status"], "locked")
        self.assertNotIn("Off", by_name, "disabled sources are not probed")
        self.assertFalse(any("generator.ryuu.lol" in url for url, _ in client.requests),
                         "locked sources must not be contacted")

    def test_probe_sends_range_and_hides_key(self):
        client = FakeClient({"hubcapmanifest.com": 206, "167.235.229.108": 404})
        self.run_check(client)
        hubcap_url, headers = next(r for r in client.requests if "hubcapmanifest" in r[0])
        self.assertEqual(headers.get("Range"), "bytes=0-0")
        self.assertNotIn("SECRET", hubcap_url)
        self.assertEqual(headers.get("Authorization"), "Bearer SECRET")

    def test_cache_and_force(self):
        client = FakeClient({"hubcapmanifest.com": 206, "167.235.229.108": 404})
        self.run_check(client)
        first = len(client.requests)
        self.assertTrue(self.run_check(client)["cached"])
        self.assertEqual(len(client.requests), first)
        self.assertFalse(self.run_check(client, force=True)["cached"])
        self.assertGreater(len(client.requests), first)

    def test_cookie_unlocks_source(self):
        self.cookie = "session=abc"
        client = FakeClient({"hubcapmanifest.com": 206, "167.235.229.108": 404,
                             "generator.ryuu.lol": 200})
        by_name = {a["name"]: a for a in self.run_check(client)["apis"]}
        self.assertEqual(by_name["Forced Ryu (Cookie)"]["status"], "available")


class FetchSourceTests(CatalogTestCase):
    """_fetch_source against the real NativeResponse class."""

    def fetch(self, status, body):
        import http_client

        class Client:
            async def get(self, url, **_):
                return http_client.NativeResponse(status, {}, body, url)

        async def fake_ensure(*_):
            return Client()

        api = {"name": "Ryuu", "url": "http://167.235.229.108/<appid>",
               "success_code": 200, "unavailable_code": 404}
        with mock.patch.object(downloads, "ensure_http_client", fake_ensure):
            return asyncio.run(downloads._fetch_source(10, api, 0))

    def test_zip_becomes_a_bundle(self):
        import io
        import zipfile
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("10.lua", 'addappid(10)\naddappid(11,1,"' + "a" * 64 + '")\n')
        bundle, status = self.fetch(200, buffer.getvalue())
        self.assertEqual(status["status"], "ok", status)
        self.assertEqual(bundle.ensure_parsed().keys.get(11), "a" * 64)

    def test_daily_limit_is_recognised(self):
        bundle, status = self.fetch(403, b'{"detail": "Daily download limit exceeded"}')
        self.assertIsNone(bundle)
        self.assertEqual(status["status"], "daily_limit")

    def test_sources_error_prefers_actionable_reason(self):
        statuses = [{"name": "A", "status": "missing"},
                    {"name": "Hubcap", "status": "daily_limit"},
                    {"name": "Ryu", "status": "unauthorized"}]
        self.assertEqual(downloads._sources_error(statuses), "dl_error:daily_limit:Hubcap")
        self.assertEqual(downloads._sources_error([{"name": "A", "status": "missing"}]),
                         "dl_error:not_available:")


if __name__ == "__main__":
    unittest.main()
