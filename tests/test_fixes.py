"""Fix catalogue, fix log, login helpers and fix extraction.

No network: HTTP is faked and files go to temporary folders.

Run from the repository root:  python -m unittest discover -s tests
"""

import asyncio
import json
import os
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import fix_catalog  # noqa: E402
import fix_log  # noqa: E402
import fixes  # noqa: E402
import lua_tools_auth  # noqa: E402
from sources import normalize_ryuu_cookie  # noqa: E402

UUID_A = "9552ad44-33fc-4a43-b1f3-92dcd69fbe33"
UUID_B = "9ae7eb59-af4a-49e3-91c3-9ea7b3c3ddb0"

LUA_TOOLS_PAYLOAD = {"appid": "1", "fixes": [
    {"id": UUID_A, "title": "", "tags": [{"name": "Online Fix", "slug": "online-fix"}],
     "hasFix": True, "createdAt": "2026-01-01"},
    {"id": UUID_B, "title": "Bypass v2", "tags": [{"name": "Bypass", "slug": "bypass"}],
     "hasFix": True, "createdAt": "2026-02-01"},
    {"id": "11111111-1111-1111-1111-111111111111", "title": "DenuvoWO",
     "tags": [{"slug": "denuvowo"}], "hasFix": True},
    {"id": "22222222-2222-2222-2222-222222222222", "title": "manifest only", "hasFix": False},
    {"id": "not-a-uuid", "hasFix": True},
]}

RYUU_CATALOG = [
    {"appid": "1", "name": "Game", "fixes": [
        {"href": "https://generator.ryuu.lol/fixes/Game Online.zip", "filename": "Game Online.zip",
         "size": "20 MB", "badges": ["Online", "Tested"]},
        {"href": "https://generator.ryuu.lol/fixes/hv.zip", "filename": "hv.zip", "badges": ["Hypervisor"]},
        {"href": "https://evil.example/x.zip", "filename": "x.zip", "badges": ["Bypass"]},
        {"href": "https://generator.ryuu.lol/fixes/../x.zip", "filename": "../x.zip", "badges": []},
    ]},
    {"appid": "2", "fixes": [{"href": "https://generator.ryuu.lol/fixes/b.zip", "filename": "b.zip"}]},
]


def run(coro):
    return asyncio.run(coro)


class CatalogParsingTests(unittest.TestCase):
    def test_lua_tools_filters_and_classifies(self):
        parsed = fix_catalog.parse_lua_tools(LUA_TOOLS_PAYLOAD)
        self.assertEqual([f["id"] for f in parsed], [UUID_A, UUID_B])
        self.assertEqual([f["category"] for f in parsed], ["online_fix", "bypass"])
        self.assertEqual(fix_catalog.parse_lua_tools("junk"), [])

    def test_ryuu_filters_hosts_and_hypervisor(self):
        fixes_ = fix_catalog.ryuu_fixes_for_app(RYUU_CATALOG, 1)
        self.assertEqual([f["id"] for f in fixes_], ["Game Online.zip"])
        self.assertEqual(fixes_[0]["category"], "online_fix")
        self.assertEqual(fixes_[0]["size"], "20 MB")
        self.assertEqual(fix_catalog.ryuu_download_url(RYUU_CATALOG[0]["fixes"][0]),
                         "https://generator.ryuu.lol/fixes/Game%20Online.zip")

    def test_rank(self):
        lua = fix_catalog.parse_lua_tools(LUA_TOOLS_PAYLOAD)
        ryuu = fix_catalog.ryuu_fixes_for_app(RYUU_CATALOG, 1)
        ranked = fix_catalog.rank_fixes(ryuu + lua)
        self.assertEqual([(f["source"], f["category"]) for f in ranked],
                         [("luatools", "bypass"), ("luatools", "online_fix"), ("ryuu", "online_fix")])
        self.assertNotIn("_order", ranked[0])


class FixLogTests(unittest.TestCase):
    LOG = ("[FIX]\nDate: 1\nFix Type: A\nDownload URL: u\nLauncher: bin/Launcher.exe\nFiles:\n"
           "bin/Launcher.exe\nwinmm.dll\n[/FIX]\n\n---\n\n[FIX]\nDate: 2\nFiles:\nwinmm.dll\nb.dll\n[/FIX]\n")

    def test_parse(self):
        entries = fix_log.parse_fix_log(self.LOG)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["launchers"], ["bin/Launcher.exe"])
        self.assertEqual(entries[1]["files"], ["winmm.dll", "b.dll"])
        self.assertEqual(fix_log.applied_payload(self.LOG),
                         {"files": ["bin/Launcher.exe", "winmm.dll", "b.dll"], "launchers": ["bin/Launcher.exe"]})
        self.assertEqual(fix_log.parse_fix_log(""), [])


class CredentialTests(unittest.TestCase):
    def test_ryuu_cookie(self):
        self.assertEqual(normalize_ryuu_cookie("abc123"), "session=abc123")
        self.assertEqual(normalize_ryuu_cookie("session=abc"), "session=abc")
        self.assertEqual(normalize_ryuu_cookie("Cookie: _ga=1; session=xyz; cf=2"), "session=xyz")
        self.assertEqual(normalize_ryuu_cookie("_ga=1; cf=2"), "")
        self.assertEqual(normalize_ryuu_cookie(""), "")
        self.assertEqual(normalize_ryuu_cookie("a b"), "")

    def test_lua_tools_code(self):
        self.assertEqual(lua_tools_auth.normalize_code(" ab12cd "), "AB12CD")
        self.assertIsNone(lua_tools_auth.normalize_code("abc"))
        self.assertIsNone(lua_tools_auth.normalize_code("ab-12c"))
        self.assertEqual(lua_tools_auth.redeem_error(404), "invalid_code")
        self.assertEqual(lua_tools_auth.redeem_error(429), "rate_limited")
        self.assertEqual(lua_tools_auth.redeem_error(None), "service_unavailable")

    def test_status_never_has_tokens(self):
        status = lua_tools_auth.public_status({"access_token": "A", "refresh_token": "R",
                                               "user": {"user_metadata": {"full_name": "x"}}})
        self.assertEqual(status, {"success": True, "configured": True, "username": "x"})


class _Resp:
    def __init__(self, status, payload=None, url=""):
        self.status_code = status
        self._payload = payload
        self.url = url

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _Client:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    async def get(self, url, **kw):
        self.calls.append(("GET", url, kw))
        return self.routes(url)

    async def head(self, url, **kw):
        self.calls.append(("HEAD", url, kw))
        return self.routes(url)


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patch = mock.patch.object(lua_tools_auth, "data_path",
                                  lambda name: os.path.join(self.tmp.name, name))
        patch.start()
        self.addCleanup(patch.stop)

    def test_resolve_lua_tools_requires_login_and_drops_dead_session(self):
        out = run(fix_catalog.resolve_download(1, "luatools", UUID_A))
        self.assertEqual(out, {"errorCode": "authentication"})

        lua_tools_auth._save({"access_token": "A", "refresh_token": "R", "expires_at": 9e12})
        client = _Client(lambda url: _Resp(401))

        async def ensure(*_):
            return client
        with mock.patch.object(fix_catalog, "ensure_http_client", ensure):
            out = run(fix_catalog.resolve_download(1, "luatools", UUID_A))
        self.assertEqual(out, {"errorCode": "authentication"})
        self.assertEqual(client.calls[0][2]["headers"], {"Authorization": "Bearer A"})
        self.assertIsNone(lua_tools_auth._load())

    def test_resolve_lua_tools_ok(self):
        lua_tools_auth._save({"access_token": "A", "refresh_token": "R", "expires_at": 9e12})
        client = _Client(lambda url: _Resp(200, {"url": "https://cdn.example/f.zip?sig=1"}))

        async def ensure(*_):
            return client
        with mock.patch.object(fix_catalog, "ensure_http_client", ensure):
            out = run(fix_catalog.resolve_download(1, "luatools", UUID_A.upper()))
        self.assertEqual(out["url"], "https://cdn.example/f.zip?sig=1")
        self.assertIn(f"fix={UUID_A}&slot=fix", client.calls[0][1])
        self.assertEqual(run(fix_catalog.resolve_download(1, "luatools", "x")), {"errorCode": "invalid_fix"})

    def test_session_file_is_private(self):
        lua_tools_auth._save({"access_token": "A", "refresh_token": "R"})
        if os.name == "posix":
            mode = os.stat(os.path.join(self.tmp.name, "lua_tools_auth.json")).st_mode & 0o777
            self.assertEqual(mode, 0o600)
        self.assertIsNotNone(lua_tools_auth._load())


class RyuuResolveTests(unittest.TestCase):
    def test_ryuu(self):
        async def catalog():
            return RYUU_CATALOG
        with mock.patch.object(fix_catalog, "load_ryuu_catalog", catalog), \
                mock.patch("api_manifest.ryuu_headers", lambda: {}):
            self.assertEqual(run(fix_catalog.resolve_download(1, "ryuu", "Game Online.zip")),
                             {"errorCode": "authentication"})
        with mock.patch.object(fix_catalog, "load_ryuu_catalog", catalog), \
                mock.patch("api_manifest.ryuu_headers", lambda: {"Cookie": "session=s"}):
            out = run(fix_catalog.resolve_download(1, "ryuu", "Game Online.zip"))
            self.assertEqual(out["url"], "https://generator.ryuu.lol/fixes/Game%20Online.zip")
            self.assertEqual(run(fix_catalog.resolve_download(1, "ryuu", "x.zip")), {"errorCode": "invalid_fix"})
            self.assertEqual(run(fix_catalog.resolve_download(2, "ryuu", "Game Online.zip")),
                             {"errorCode": "invalid_fix"})


class LegacyProbeTests(unittest.TestCase):
    def test_redirect_to_home_is_not_a_fix(self):
        url = "https://files.luatools.work/GameBypasses/1.zip"
        client = _Client(lambda u: _Resp(200, url="https://luatools.work/"))
        self.assertEqual(run(fixes._probe_fix(client, url)), 404)
        client = _Client(lambda u: _Resp(200, url=url))
        self.assertEqual(run(fixes._probe_fix(client, url)), 200)

    def test_index_lists(self):
        self.assertEqual(fixes._index_lists({"genericFixes": ["1", 2, "x"], "onlineFixes": []}),
                         {"generic": {1, 2}, "online": set()})
        self.assertEqual(fixes._index_lists({"genericFixes": []}), {})
        self.assertEqual(fixes._index_lists("<html>"), {})

    def test_allowed_hosts(self):
        self.assertTrue(fixes._fix_url_allowed("https://files.luatools.work/OnlineFix1/1.zip"))
        self.assertFalse(fixes._fix_url_allowed("http://files.luatools.work/OnlineFix1/1.zip"))
        self.assertFalse(fixes._fix_url_allowed("https://evil.example/1.zip"))
        self.assertFalse(fixes._fix_url_allowed("https://u:p@files.luatools.work/1.zip"))


class ExtractionTests(unittest.TestCase):
    def test_log_records_only_new_launchers(self):
        with tempfile.TemporaryDirectory() as game, tempfile.TemporaryDirectory() as tmp:
            open(os.path.join(game, "Launcher.exe"), "w").close()  # the game's own
            archive = os.path.join(tmp, "fix.zip")
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("Launcher.exe", "x")
                zf.writestr("bin/x_launcher.exe", "x")
                zf.writestr("winmm.dll", "x")
                zf.writestr("../escape.dll", "x")
            fixes._extract_fix_sync(7, archive, game, "Bypass", "G", "https://cdn/f.zip?sig=SECRET")
            with open(os.path.join(game, "luatools-fix-log-7.log"), encoding="utf-8") as fh:
                log = fh.read()
            self.assertNotIn("SECRET", log)
            payload = fix_log.applied_payload(log)
            self.assertEqual(payload["launchers"], ["bin/x_launcher.exe"])
            self.assertIn("winmm.dll", payload["files"])
            self.assertNotIn("../escape.dll", payload["files"])
            self.assertFalse(os.path.exists(os.path.join(os.path.dirname(game), "escape.dll")))

    def test_unfix_never_leaves_the_game_folder(self):
        with tempfile.TemporaryDirectory() as root:
            game = os.path.join(root, "game")
            os.makedirs(game)
            outside = os.path.join(root, "keep.txt")
            open(outside, "w").close()
            open(os.path.join(game, "a.dll"), "w").close()
            with open(os.path.join(game, "luatools-fix-log-7.log"), "w", encoding="utf-8") as fh:
                fh.write("[FIX]\nDate: 1\nFiles:\na.dll\n../keep.txt\n[/FIX]\n")
            fixes._unfix_game_worker(7, game)
            self.assertTrue(os.path.exists(outside))
            self.assertFalse(os.path.exists(os.path.join(game, "a.dll")))
            self.assertEqual(fixes._get_unfix_state(7)["filesRemoved"], 1)


class RarFixTests(unittest.TestCase):
    """A fix downloaded as a .rar (the online-fix mirror) goes through 7z/bsdtar."""

    def _fake_extractor(self, tool, archive, dest):
        os.makedirs(os.path.join(dest, "bin"), exist_ok=True)
        with open(os.path.join(dest, "OnlineFix64.dll"), "w") as fh:
            fh.write("x")
        with open(os.path.join(dest, "bin", "Launcher.exe"), "w") as fh:
            fh.write("x")
        return True

    def test_archive_kind(self):
        with tempfile.TemporaryDirectory() as tmp:
            rar = os.path.join(tmp, "a")
            with open(rar, "wb") as fh:
                fh.write(b"Rar!\x1a\x07\x01\x00rest")
            seven = os.path.join(tmp, "b")
            with open(seven, "wb") as fh:
                fh.write(b"7z\xbc\xaf\x27\x1c\x00\x04")
            junk = os.path.join(tmp, "c")
            with open(junk, "wb") as fh:
                fh.write(b"<html>")
            self.assertEqual(fixes._archive_kind(rar), "rar")
            self.assertEqual(fixes._archive_kind(seven), "7z")
            self.assertEqual(fixes._archive_kind(junk), "")

    def test_rar_download_is_unpacked_and_logged(self):
        with tempfile.TemporaryDirectory() as game, tempfile.TemporaryDirectory() as tmp:
            archive = os.path.join(tmp, "fix.rar")
            with open(archive, "wb") as fh:
                fh.write(b"Rar!\x1a\x07\x01\x00")
            with mock.patch.object(fixes, "_find_extractor", return_value="/usr/bin/7z"), \
                    mock.patch.object(fixes, "_run_extractor", side_effect=self._fake_extractor):
                fixes._extract_fix_sync(9, archive, game, "Online Fix (mirror)", "G", "https://m/x.rar")
            self.assertTrue(os.path.exists(os.path.join(game, "OnlineFix64.dll")))
            with open(os.path.join(game, "luatools-fix-log-9.log"), encoding="utf-8") as fh:
                payload = fix_log.applied_payload(fh.read())
            self.assertIn("OnlineFix64.dll", payload["files"])
            self.assertEqual(payload["launchers"], ["bin/Launcher.exe"])
            self.assertEqual(fixes._get_fix_download_state(9)["status"], "done")

    def test_rar_without_extractor_fails_cleanly(self):
        with tempfile.TemporaryDirectory() as game, tempfile.TemporaryDirectory() as tmp:
            archive = os.path.join(tmp, "fix.rar")
            with open(archive, "wb") as fh:
                fh.write(b"Rar!\x1a\x07\x01\x00")
            with mock.patch.object(fixes, "_find_extractor", return_value=""):
                fixes._extract_fix_sync(10, archive, game, "Online Fix (mirror)", "G", "https://m/x.rar")
            self.assertEqual(fixes._get_fix_download_state(10)["errorCode"], "no_extractor")
            self.assertEqual(os.listdir(game), [])

    def test_mirror_host_is_allowed(self):
        self.assertTrue(fixes._fix_url_allowed("https://api.perondepot.xyz/all/Game%20-%20x.rar"))
        self.assertFalse(fixes._fix_url_allowed("http://api.perondepot.xyz/all/x.rar"))


class CatalogScreenParsingTests(unittest.TestCase):
    UUID = "3ba1a3f3-0704-41ea-8abd-3ac1d3876908"

    def test_listings(self):
        tag = {"id": "t1", "name": "Online Fix", "slug": "online-fix", "color": "#3b82f6"}
        parsed = fix_catalog.parse_listings({
            "games": [
                {"appid": "470220", "name": "UNO", "fixCount": 3, "tags": [tag],
                 "header_image": "https://shared.akamai.steamstatic.com/a/header.jpg"},
                {"appid": "abc", "name": "bad"},
                {"appid": "5", "name": "Evil", "header_image": "https://evil.example/x.jpg",
                 "tags": [{"id": "t2", "name": "X", "color": "red;background:url(x)"}]},
            ],
            "tags": [tag],
        })
        self.assertEqual([g["appid"] for g in parsed["games"]], [470220, 5])
        self.assertEqual(parsed["games"][0]["tags"], ["t1"])
        self.assertEqual(parsed["games"][0]["fixCount"], 3)
        self.assertEqual(parsed["games"][1]["image"], "")
        self.assertEqual(parsed["tags"][0]["color"], "#3b82f6")
        self.assertEqual(fix_catalog.parse_listings(None), {"games": [], "tags": []})

    def test_game_fixes_keep_manifest_only_and_flag_windows_only(self):
        fixes_ = fix_catalog.parse_game_fixes({"fixes": [
            {"id": self.UUID, "title": "Generic", "hasFix": True, "hasManifest": True,
             "tags": [{"id": "t", "name": "Generic", "slug": "generic", "color": "#ec4899"}]},
            {"id": "687ecb22-8141-48c4-90f9-234c87a49258", "title": "m", "hasFix": False, "hasManifest": True},
            {"id": "11111111-2222-3333-4444-555555555555", "title": "DenuvOwO", "hasFix": True,
             "tags": [{"id": "d", "name": "DenuvOwO"}]},
            {"id": "not-a-uuid", "hasFix": True},
            {"id": "99999999-2222-3333-4444-555555555555", "hasFix": False, "hasManifest": False},
        ]})
        self.assertEqual(len(fixes_), 3)
        self.assertTrue(fixes_[0]["applicable"])
        self.assertEqual((fixes_[1]["hasFix"], fixes_[1]["hasManifest"], fixes_[1]["applicable"]), (False, True, False))
        self.assertEqual(fixes_[2]["category"], "denuvowo")
        self.assertFalse(fixes_[2]["applicable"])

    def test_manifest_slot_only_for_luatools(self):
        result = asyncio.run(fix_catalog.resolve_download(1, "ryuu", "x", "manifest"))
        self.assertEqual(result, {"errorCode": "invalid_fix"})
        result = asyncio.run(fix_catalog.resolve_download(1, "luatools", self.UUID, "evil"))
        self.assertEqual(result, {"errorCode": "invalid_fix"})


if __name__ == "__main__":
    unittest.main()
