"""Tests for backend/smart_merge.py.

Adapted from luatools-moon's scripts/test-smart-merge.lua (AGPL-3.0,
https://github.com/swwayps/luatools-moon), mapped onto this module's API.

Run from the repository root:  python -m unittest discover -s tests
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import smart_merge as merge  # noqa: E402
from smart_merge import ManifestItem, SourceBundle  # noqa: E402

K1 = "a" * 64
K2 = "b" * 64
K3 = "c" * 64
BIG_GID = "3238948344654627795"


def _u32(n: int) -> bytes:
    return n.to_bytes(4, "little")


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def valid_manifest(depot: int, gid, created: int) -> bytes:
    metadata = (bytes([8]) + _varint(depot)
                + bytes([16]) + _varint(int(gid))
                + bytes([24]) + _varint(created))
    return (_u32(0x71F617D0) + _u32(0)
            + _u32(0x1F4812BE) + _u32(len(metadata)) + metadata)


def steamcmd_payload(appid: int, depots: dict) -> dict:
    return {"data": {str(appid): {"depots": depots}}}


# Same depot layout as the upstream appinfo fixture, in SteamCMD-API JSON form.
DEPOTS_JSON = steamcmd_payload(10, {
    "11": {"config": {"oslist": "windows"},
           "manifests": {"public": {"gid": "9001"}}},
    "12": {"config": {"oslist": "linux"}, "dlcappid": "1200",
           "manifests": {"public": {"gid": "9002"}}},
    "1201": {"dlcappid": "1201"},
    "13": {"config": {"oslist": "macos"},
           "manifests": {"public": {"gid": "9003"}}},
    "branches": {"public": {"buildid": "1"}},
})


class ParseLuaTests(unittest.TestCase):
    def test_basic_declarations(self):
        parsed = merge.parse_lua(
            "addappid(10)\n"
            f'addappid(11, 1, "{K1}")\n'
            f'-- addappid(12, 1, "{K2}")\n'
            'setManifestid(11, "9001", 123)\n'
            'print("must be dropped -- intact")\n')
        self.assertIn(10, parsed.bare)
        self.assertEqual(parsed.keys.get(11), K1)
        self.assertNotIn(12, parsed.keys)
        self.assertEqual(parsed.manifests.get(11), "9001")

    def test_uppercase_key_is_normalized(self):
        parsed = merge.parse_lua(f'addappid(11,1,"{K1.upper()}")')
        self.assertEqual(parsed.keys.get(11), K1)

    def test_short_key_is_rejected(self):
        parsed = merge.parse_lua('addappid(11,1,"abcd")')
        self.assertNotIn(11, parsed.keys)

    def test_multiline_comments_and_strings(self):
        parsed = merge.parse_lua(
            f'--[[\naddappid(20)\naddappid(21,1,"{K2}")\n]]\n'
            '[=[\naddappid(22)\nsetManifestid(21,"9002")\n]=]\n')
        self.assertNotIn(20, parsed.bare)
        self.assertNotIn(21, parsed.keys)
        self.assertNotIn(22, parsed.bare)
        self.assertNotIn(21, parsed.manifests)

    def test_resumes_after_long_block_terminators(self):
        parsed = merge.parse_lua(
            "--[=[ ignored\naddappid(99)\n]=] addappid(23)\n"
            "[==[addappid(98)]==] addappid(24)\n")
        self.assertIn(23, parsed.bare)
        self.assertIn(24, parsed.bare)
        self.assertNotIn(99, parsed.bare)
        self.assertNotIn(98, parsed.bare)

    def test_crlf_line_endings(self):
        parsed = merge.parse_lua(f'addappid(10)\r\naddappid(11,1,"{K1}")\r\n')
        self.assertIn(10, parsed.bare)
        self.assertEqual(parsed.keys.get(11), K1)

    def test_commented_manifest_only_with_flag(self):
        text = '--setManifestid(11, "9001")\n'
        self.assertNotIn(11, merge.parse_lua(text).manifests)
        self.assertEqual(
            merge.parse_lua(text, include_commented=True).manifests.get(11), "9001")


class MergeTests(unittest.TestCase):
    def _sources(self):
        return [
            SourceBundle(name="Sushi", index=2, priority=2,
                         lua_text=f'addappid(10)\naddappid(11,1,"{K2}")\n'),
            SourceBundle(name="Hubcap", index=0, priority=0, exact_current={11},
                         lua_text=f'addappid(10)\naddappid(11,1,"{K1}")\n'),
            SourceBundle(name="Ryuu", index=1, priority=1,
                         lua_text=f'addappid(12,1,"{K3}")\naddappid(11,1,"{K2}")\n'),
        ]

    def test_union_and_exact_current_wins(self):
        result = merge.merge_sources(10, self._sources())
        self.assertEqual(result.keys.get(12), K3)
        self.assertEqual(result.keys.get(11), K1)
        self.assertEqual(len(result.conflicts), 1)

    def test_consensus_outranks_priority(self):
        result = merge.merge_sources(10, [
            SourceBundle(name="first", index=0, priority=0,
                         lua_text=f'addappid(11,1,"{K1}")'),
            SourceBundle(name="second", index=1, priority=1,
                         lua_text=f'addappid(11,1,"{K2}")'),
            SourceBundle(name="third", index=2, priority=2,
                         lua_text=f'addappid(11,1,"{K2}")'),
        ])
        self.assertEqual(result.keys.get(11), K2)

    def test_priority_breaks_tie(self):
        result = merge.merge_sources(10, [
            SourceBundle(name="late", index=4, priority=4,
                         lua_text=f'addappid(11,1,"{K2}")'),
            SourceBundle(name="early", index=1, priority=1,
                         lua_text=f'addappid(11,1,"{K1}")'),
        ])
        self.assertEqual(result.keys.get(11), K1)

    def test_emission_is_order_independent_and_clean(self):
        forward = merge.emit_lua(10, merge.merge_sources(10, self._sources()))
        backward = merge.emit_lua(
            10, merge.merge_sources(10, list(reversed(self._sources()))))
        self.assertEqual(forward, backward)
        self.assertTrue(forward.startswith("addappid(10)\n"))
        self.assertIn(f'addappid(12,1,"{K3}")', forward)
        self.assertNotIn("print", forward)

    def test_invalid_appid_raises(self):
        with self.assertRaises(ValueError):
            merge.merge_sources(0, [])


class DepotInfoTests(unittest.TestCase):
    def setUp(self):
        self.depots = merge.depot_info_from_steamcmd(10, DEPOTS_JSON)

    def test_classification(self):
        self.assertEqual(self.depots[11].kind, "base")
        self.assertTrue(self.depots[11].relevant)
        self.assertEqual(self.depots[12].kind, "dlc")
        self.assertTrue(self.depots[12].relevant)
        self.assertEqual(self.depots[1201].kind, "virtual_dlc")
        self.assertFalse(self.depots[13].relevant)

    def test_non_numeric_keys_ignored(self):
        self.assertNotIn("branches", self.depots)
        self.assertEqual(set(self.depots), {11, 12, 13, 1201})

    def test_preserves_64bit_gid(self):
        depots = merge.depot_info_from_steamcmd(10, steamcmd_payload(10, {
            "11": {"manifests": {"public": {"gid": BIG_GID}}}}))
        self.assertEqual(depots[11].gid, BIG_GID)

    def test_legacy_string_manifest_entry(self):
        depots = merge.depot_info_from_steamcmd(10, steamcmd_payload(10, {
            "11": {"manifests": {"public": "9001"}}}))
        self.assertEqual(depots[11].gid, "9001")

    def test_garbage_payload(self):
        self.assertEqual(merge.depot_info_from_steamcmd(10, None), {})
        self.assertEqual(merge.depot_info_from_steamcmd(10, {"data": []}), {})


class EvaluateTests(unittest.TestCase):
    def setUp(self):
        self.depots = merge.depot_info_from_steamcmd(10, DEPOTS_JSON)

    def test_base_key_is_enough(self):
        ev = merge.evaluate(10, [SourceBundle(
            name="Base", lua_text=f'addappid(10)\naddappid(11,1,"{K1}")\n')],
            self.depots)
        self.assertTrue(ev.usable)
        self.assertEqual(ev.base_key_count, 1)
        self.assertEqual(ev.dlc_key_count, 0)

    def test_dlc_key_alone_is_not_usable(self):
        ev = merge.evaluate(10, [SourceBundle(
            name="DLC only", lua_text=f'addappid(10)\naddappid(12,1,"{K2}")\n')],
            self.depots)
        self.assertFalse(ev.usable)
        self.assertEqual(ev.reason, "no_usable_base_key")

    def test_unknown_depots_fall_back_to_any_key(self):
        ev = merge.evaluate(10, [SourceBundle(
            name="Token limited", lua_text=f'addappid(10)\naddappid(99,1,"{K3}")\n')],
            {})
        self.assertTrue(ev.usable)

    def test_wrong_app(self):
        ev = merge.evaluate(10, [SourceBundle(
            name="Other", lua_text=f'addappid(55)\naddappid(56,1,"{K1}")\n')],
            self.depots)
        self.assertFalse(ev.usable)
        self.assertEqual(ev.reason, "wrong_app")

    def test_nothing_parseable(self):
        ev = merge.evaluate(10, [SourceBundle(name="Empty", lua_text="-- nada\n")],
                            self.depots)
        self.assertFalse(ev.usable)
        self.assertEqual(ev.reason, "no_usable_game_lua")

    def test_exact_current_is_derived_from_public_gid(self):
        ev = merge.evaluate(10, [
            SourceBundle(name="old", index=0, priority=0,
                         lua_text=f'addappid(10)\naddappid(11,1,"{K2}")\n'),
            SourceBundle(name="current", index=1, priority=1,
                         lua_text=(f'addappid(10)\naddappid(11,1,"{K1}")\n'
                                   'setManifestid(11, "9001")\n')),
        ], self.depots)
        self.assertEqual(ev.result.keys.get(11), K1)


class ManifestTests(unittest.TestCase):
    def test_header_roundtrip(self):
        meta = merge.parse_manifest_header(
            valid_manifest(11, BIG_GID, 1700000000), 11, BIG_GID)
        self.assertIsNotNone(meta)
        self.assertEqual(meta.depot, 11)
        self.assertEqual(meta.gid, BIG_GID)
        self.assertEqual(meta.creation_time, 1700000000)

    def test_terminal_marker(self):
        data = valid_manifest(11, BIG_GID, 1700000000) + _u32(0x32C415AB)
        self.assertIsNotNone(merge.parse_manifest_header(data, 11, BIG_GID))

    def test_rejections(self):
        self.assertIsNone(merge.parse_manifest_header(b"broken", 11, BIG_GID))
        self.assertIsNone(merge.parse_manifest_header(
            valid_manifest(12, BIG_GID, 1700000000), 11, BIG_GID))
        self.assertIsNone(merge.parse_manifest_header(
            valid_manifest(11, 18446744073709551616, 1700000000)))
        self.assertIsNone(merge.parse_manifest_header(b""))

    def test_select_newest_wins(self):
        chosen = merge.select_preferred([
            ManifestItem(depot=11, gid="9001", creation_time=100, priority=0, source_index=0),
            ManifestItem(depot=11, gid="9002", creation_time=200, priority=1, source_index=1),
        ], {11: "9001"})
        self.assertEqual(chosen[11], "9002")

    def test_creation_outranks_numeric_gid(self):
        chosen = merge.select_preferred([
            ManifestItem(depot=11, gid="9999999999999999999", creation_time=100, priority=0),
            ManifestItem(depot=11, gid="2", creation_time=200, priority=2),
        ], {})
        self.assertEqual(chosen[11], "2")

    def test_manifest_references_prefer_current_then_priority(self):
        sources = [
            SourceBundle(name="low", index=1, priority=1,
                         lua_text='setManifestid(11, "222")\nsetManifestid(12, "777")\n'),
            SourceBundle(name="high", index=0, priority=0,
                         lua_text='setManifestid(11, "111")\nsetManifestid(12, "666")\n'),
        ]
        refs = merge.manifest_references(sources, {12: "777"})
        self.assertEqual(refs[11], "111")   # highest priority, none is current
        self.assertEqual(refs[12], "777")   # current public gid wins

    def test_current_gid_breaks_timestamp_tie(self):
        chosen = merge.select_preferred([
            ManifestItem(depot=11, gid="100", creation_time=-1, priority=0),
            ManifestItem(depot=11, gid=BIG_GID, creation_time=-1, priority=2),
        ], {11: BIG_GID})
        self.assertEqual(chosen[11], BIG_GID)


if __name__ == "__main__":
    unittest.main()
