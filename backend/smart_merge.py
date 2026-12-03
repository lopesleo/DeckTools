"""Aggregation of game manifest data coming from several APIs at once.

The download flow used to be *first-success*: it walked the enabled APIs and
stopped at the first one that returned a usable zip.  A game whose decryption
key lives on one source and whose manifest lives on another failed on both,
even though together they had everything needed.

This module merges instead.  Every enabled source contributes what it has and
the result is the union, with a documented tie-break for the parts that can
disagree (a depot key).

Everything here is **pure**: no filesystem, no network, no Decky.  The caller
(``downloads.py``) does the I/O and hands the bytes in.  That keeps the tricky
parsing testable with a stock interpreter, without a Deck.

Adapted from ``plugin/backend/smart_merge.lua`` of luatools-moon
(https://github.com/swwayps/luatools-moon), licensed AGPL-3.0.  This file is
distributed under the same license; see LICENSE.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# Largest value a manifest gid can hold (uint64).
_MAX_UINT64 = (1 << 64) - 1

# Section markers of Steam's binary .manifest container.
_MAGIC_PAYLOAD = 0x71F617D0
_MAGIC_METADATA = 0x1F4812BE
_MAGIC_TERMINAL = 0x32C415AB

# Steam Play compat runtimes are irrelevant here; only these two OS families
# can actually be installed and run through this plugin.
_RELEVANT_OS = {"linux", "windows", "win"}


# ---------------------------------------------------------------------------
# Small validators
# ---------------------------------------------------------------------------

def positive_integer(value: Any) -> Optional[int]:
    """Return ``value`` as a positive int, or None when it is not one."""
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def normalize_decimal(value: Any) -> Optional[str]:
    """Return a canonical decimal string for a uint64, or None when invalid.

    Manifest gids are compared as strings all over the place, so "0123" and
    "123" have to collapse to the same value or the same manifest looks like
    two different ones.
    """
    text = str(value or "").strip()
    if not text.isdigit():
        return None
    text = text.lstrip("0") or "0"
    if text == "0" or len(text) > 20:
        return None
    try:
        if int(text) > _MAX_UINT64:
            return None
    except ValueError:
        return None
    return text


# ---------------------------------------------------------------------------
# Lua parsing
# ---------------------------------------------------------------------------

@dataclass
class ParsedLua:
    """What a single source's ``.lua`` declares."""

    bare: set = field(default_factory=set)          # addappid(id)
    keys: Dict[int, str] = field(default_factory=dict)       # depot -> hex64 key
    manifests: Dict[int, str] = field(default_factory=dict)  # depot -> gid

    def is_empty(self) -> bool:
        return not self.bare and not self.keys and not self.manifests


_RE_BARE = re.compile(r"^addappid\s*\(\s*(\d+)\s*\)\s*;?\s*$")
_RE_KEY = re.compile(
    r"^addappid\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*['\"]([0-9A-Fa-f]+)['\"]\s*\)\s*;?\s*$"
)
_RE_MANIFEST = re.compile(r"^setManifestid\s*\(\s*(\d+)\s*,\s*['\"](\d+)['\"]\s*[,)]")
_RE_COMMENTED_MANIFEST = re.compile(r"^(\s*)--\s*(setManifestid\s*\()")


def _long_bracket_open(line: str, pos: int) -> Tuple[Optional[str], int]:
    """Match a Lua long-bracket opener at ``pos``: ``[[``, ``[=[``, ``[==[``...

    Returns ``(closing_delimiter, width)`` or ``(None, 0)``.
    """
    match = re.match(r"\[(=*)\[", line[pos:])
    if not match:
        return None, 0
    equals = match.group(1)
    return "]" + equals + "]", len(equals) + 2


def _strip_non_code(line: str, long_close: Optional[str]) -> Tuple[str, Optional[str]]:
    """Blank out comments and long strings, keeping quoted strings intact.

    A regex over the raw text would happily pick up an ``addappid`` sitting
    inside a comment or a string literal, so the merge has to see code only.
    ``long_close`` carries an unterminated long bracket across lines.
    """
    out: List[str] = []
    pos = 0
    length = len(line)

    while pos < length:
        if long_close:
            index = line.find(long_close, pos)
            if index == -1:
                return "".join(out), long_close
            out.append(" ")
            pos = index + len(long_close)
            long_close = None
            continue

        char = line[pos]
        if char in ('"', "'"):
            quote = char
            escaped = False
            out.append(char)
            pos += 1
            while pos < length:
                char = line[pos]
                out.append(char)
                pos += 1
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == quote:
                    break
            continue

        if line.startswith("--", pos):
            close, width = _long_bracket_open(line, pos + 2)
            if not close:
                break  # line comment: the rest of the line is not code
            out.append(" ")
            long_close = close
            pos += 2 + width
            continue

        close, width = _long_bracket_open(line, pos)
        if close:
            out.append(" ")
            long_close = close
            pos += width
            continue

        out.append(char)
        pos += 1

    return "".join(out), long_close


def parse_lua(text: str, include_commented: bool = False) -> ParsedLua:
    """Extract appids, depot keys and manifest ids from a stplug-in ``.lua``.

    ``include_commented`` re-enables ``--setManifestid(...)`` lines.  We comment
    those out on install (see ``_process_and_install_lua``) so Steam does not
    pin the version and offer an "Update"; without this flag, re-merging an
    already installed game would silently drop every manifest it has.
    """
    parsed = ParsedLua()
    normalized = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    long_close: Optional[str] = None

    for raw in normalized.split("\n"):
        if include_commented:
            raw = _RE_COMMENTED_MANIFEST.sub(r"\1\2", raw)

        cleaned, long_close = _strip_non_code(raw, long_close)
        line = cleaned.strip()
        if not line:
            continue

        match = _RE_BARE.match(line)
        if match:
            appid = positive_integer(match.group(1))
            if appid:
                parsed.bare.add(appid)
            continue

        match = _RE_KEY.match(line)
        if match and len(match.group(3)) == 64:
            depot = positive_integer(match.group(1))
            if depot:
                parsed.keys[depot] = match.group(3).lower()
            continue

        match = _RE_MANIFEST.match(line)
        if match:
            depot = positive_integer(match.group(1))
            gid = normalize_decimal(match.group(2))
            if depot and gid:
                parsed.manifests[depot] = gid

    return parsed


# ---------------------------------------------------------------------------
# Source bundles and merging
# ---------------------------------------------------------------------------

@dataclass
class ManifestItem:
    """One ``.manifest`` binary a source shipped."""

    depot: int
    gid: str
    data: bytes = b""
    creation_time: int = -1
    priority: int = 1 << 30
    source_index: int = 1 << 30
    source_name: str = ""


@dataclass
class SourceBundle:
    """Everything one API returned for a given appid."""

    name: str
    index: int = 1 << 30
    priority: int = 1 << 30
    lua_text: str = ""
    manifests: List[ManifestItem] = field(default_factory=list)
    parsed: Optional[ParsedLua] = None
    # depot ids whose shipped gid matches the current public gid
    exact_current: set = field(default_factory=set)

    def ensure_parsed(self) -> ParsedLua:
        if self.parsed is None:
            self.parsed = parse_lua(self.lua_text)
        return self.parsed


@dataclass
class KeyConflict:
    depot: int
    selected: str
    candidates: int


@dataclass
class MergeResult:
    bare: set = field(default_factory=set)
    keys: Dict[int, str] = field(default_factory=dict)
    # depot -> every gid any source mentioned for it
    manifest_refs: Dict[int, set] = field(default_factory=dict)
    conflicts: List[KeyConflict] = field(default_factory=list)
    contributors: List[str] = field(default_factory=list)


@dataclass
class _KeyCandidate:
    key: str
    votes: int = 0
    exact: bool = False
    priority: int = 1 << 30
    source_index: int = 1 << 30


def _candidate_better(a: _KeyCandidate, b: Optional[_KeyCandidate]) -> bool:
    """Tie-break between two keys claimed for the same depot.

    Order: matches the current public manifest, then how many sources agree,
    then the source's position in api.json, then arrival order.
    """
    if b is None:
        return True
    if a.exact != b.exact:
        return a.exact
    if a.votes != b.votes:
        return a.votes > b.votes
    if a.priority != b.priority:
        return a.priority < b.priority
    return a.source_index < b.source_index


def merge_sources(appid: int, sources: Sequence[SourceBundle]) -> MergeResult:
    """Combine every source's ``.lua`` into one."""
    resolved_appid = positive_integer(appid)
    if not resolved_appid:
        raise ValueError("invalid appid")

    result = MergeResult(bare={resolved_appid})
    key_candidates: Dict[int, Dict[str, _KeyCandidate]] = {}
    seen_contributors: set = set()

    for source in sources:
        parsed = source.ensure_parsed()
        contributed = False

        for depot_id in parsed.bare:
            result.bare.add(depot_id)
            contributed = True

        for depot, gid in parsed.manifests.items():
            result.manifest_refs.setdefault(depot, set()).add(gid)
            contributed = True

        for depot, key in parsed.keys.items():
            group = key_candidates.setdefault(depot, {}).get(key)
            if group is None:
                group = _KeyCandidate(key=key, priority=source.priority,
                                      source_index=source.index)
                key_candidates[depot][key] = group
            group.votes += 1
            if depot in source.exact_current:
                group.exact = True
            if (source.priority, source.index) < (group.priority, group.source_index):
                group.priority, group.source_index = source.priority, source.index
            contributed = True

        if contributed:
            label = source.name or f"source-{source.index}"
            if label not in seen_contributors:
                seen_contributors.add(label)
                result.contributors.append(label)

    for depot, groups in key_candidates.items():
        best: Optional[_KeyCandidate] = None
        for candidate in groups.values():
            if _candidate_better(candidate, best):
                best = candidate
        if best is None:
            continue
        result.keys[depot] = best.key
        if len(groups) > 1:
            result.conflicts.append(
                KeyConflict(depot=depot, selected=best.key, candidates=len(groups))
            )

    result.contributors.sort()
    result.conflicts.sort(key=lambda c: c.depot)
    return result


def emit_lua(appid: int, result: MergeResult) -> str:
    """Render a merged result back into stplug-in ``.lua`` form."""
    resolved_appid = positive_integer(appid)
    if not resolved_appid:
        raise ValueError("invalid appid")

    lines = [f"addappid({resolved_appid})"]
    for depot_id in sorted(result.bare):
        if depot_id != resolved_appid:
            lines.append(f"addappid({depot_id})")
    for depot_id in sorted(result.keys):
        lines.append(f'addappid({depot_id},1,"{result.keys[depot_id]}")')
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Binary .manifest parsing
# ---------------------------------------------------------------------------

@dataclass
class ManifestMetadata:
    depot: int
    gid: str
    creation_time: int = -1


def _u32le(data: bytes, pos: int) -> Optional[int]:
    if pos + 4 > len(data):
        return None
    return int.from_bytes(data[pos:pos + 4], "little")


def _read_varint(data: bytes, pos: int, limit: int) -> Tuple[Optional[int], int]:
    """Read a protobuf varint bounded by ``limit`` (exclusive)."""
    value = 0
    shift = 0
    for _ in range(10):
        if pos >= limit:
            return None, pos
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, pos
        shift += 7
    return None, pos


def _parse_metadata(data: bytes, start: int, end: int) -> Optional[ManifestMetadata]:
    """Parse the protobuf metadata section (depot, gid, creation time)."""
    pos = start
    depot: Optional[int] = None
    gid: Optional[str] = None
    creation_time = -1

    while pos < end:
        tag, pos = _read_varint(data, pos, end)
        if tag is None:
            return None
        fieldnum, wire = tag >> 3, tag & 0x7

        if wire == 0:
            value, pos = _read_varint(data, pos, end)
            if value is None:
                return None
            if fieldnum == 1:
                depot = positive_integer(value)
            elif fieldnum == 2:
                gid = normalize_decimal(value)
            elif fieldnum == 3:
                creation_time = int(value)
        elif wire == 1:
            pos += 8
        elif wire == 2:
            length, pos = _read_varint(data, pos, end)
            if length is None:
                return None
            pos += length
        elif wire == 5:
            pos += 4
        else:
            return None

        if pos > end:
            return None

    if depot is None or gid is None:
        return None
    return ManifestMetadata(depot=depot, gid=gid, creation_time=creation_time)


def parse_manifest_header(
    data: bytes,
    expected_depot: Any = None,
    expected_gid: Any = None,
) -> Optional[ManifestMetadata]:
    """Validate a binary ``.manifest`` and return its metadata.

    The container is a run of ``magic|length|payload`` sections closed by a
    terminal marker.  We require the payload section to be present and the
    metadata to name a depot and gid — that is what lets us reject a file whose
    *name* promises a depot/gid its *content* does not, before it reaches
    depotcache.
    """
    data = bytes(data or b"")
    pos = 0
    saw_payload = False
    metadata: Optional[ManifestMetadata] = None

    while pos < len(data):
        magic = _u32le(data, pos)
        if magic is None:
            return None

        if magic == _MAGIC_TERMINAL:
            if pos + 4 != len(data):
                return None  # terminal marker must be the last thing in the file
            break

        length = _u32le(data, pos + 4)
        if length is None:
            return None
        start = pos + 8
        end = start + length
        if end > len(data):
            return None

        if magic == _MAGIC_PAYLOAD:
            saw_payload = True
        elif magic == _MAGIC_METADATA:
            metadata = _parse_metadata(data, start, end)
            if metadata is None:
                return None

        pos = end

    if not saw_payload or metadata is None:
        return None

    wanted_depot = positive_integer(expected_depot)
    if wanted_depot is not None and metadata.depot != wanted_depot:
        return None
    wanted_gid = normalize_decimal(expected_gid)
    if wanted_gid is not None and metadata.gid != wanted_gid:
        return None
    return metadata


# ---------------------------------------------------------------------------
# Manifest selection
# ---------------------------------------------------------------------------

def select_preferred_items(
    manifests: Iterable[ManifestItem],
    current_gids: Optional[Dict[int, str]] = None,
) -> Dict[int, ManifestItem]:
    """Pick one manifest per depot.

    Order: newest creation time, then the one matching the current public gid,
    then source priority, then arrival order, then the gid itself so the choice
    is deterministic when everything else ties.
    """
    current_gids = current_gids or {}
    grouped: Dict[int, List[ManifestItem]] = {}
    for item in manifests:
        grouped.setdefault(item.depot, []).append(item)

    selected: Dict[int, ManifestItem] = {}
    for depot, items in grouped.items():
        current = current_gids.get(depot)

        def sort_key(item: ManifestItem) -> tuple:
            gid = str(item.gid or "")
            return (
                -item.creation_time,
                0 if (current and gid == current) else 1,
                item.priority,
                item.source_index,
                len(gid),
                gid,
            )

        selected[depot] = min(items, key=sort_key)
    return selected


def select_preferred(
    manifests: Iterable[ManifestItem],
    current_gids: Optional[Dict[int, str]] = None,
) -> Dict[int, str]:
    """Same as :func:`select_preferred_items`, but returning depot -> gid."""
    return {
        depot: item.gid
        for depot, item in select_preferred_items(manifests, current_gids).items()
    }


def manifest_references(
    sources: Sequence[SourceBundle],
    current_gids: Optional[Dict[int, str]] = None,
) -> Dict[int, str]:
    """Pick one ``setManifestid`` gid per depot from the sources' ``.lua`` text.

    Used for depots no source shipped a ``.manifest`` binary for: the download
    still needs a manifest id, exactly as the single-source flow kept every
    ``setManifestid`` line it received.  The current public gid wins when any
    source names it; otherwise the highest-priority source's choice does.
    """
    current_gids = current_gids or {}
    ordered = sorted(sources, key=lambda s: (s.priority, s.index))
    chosen: Dict[int, str] = {}
    for source in ordered:
        for depot, gid in source.ensure_parsed().manifests.items():
            if depot not in chosen or gid == current_gids.get(depot):
                chosen[depot] = gid
    return chosen


# ---------------------------------------------------------------------------
# Depot info (from the SteamCMD API) and the usability verdict
# ---------------------------------------------------------------------------

@dataclass
class DepotInfo:
    depot_id: int
    gid: Optional[str] = None
    dlcappid: Optional[int] = None
    oslist: str = ""
    kind: str = "unknown"      # base | dlc | virtual_dlc | unknown
    relevant: bool = True


def _os_is_relevant(oslist: str) -> bool:
    text = str(oslist or "").lower().strip()
    if not text:
        return True  # cross-platform depot
    return any(part in _RELEVANT_OS for part in re.split(r"[,\s]+", text) if part)


def depot_info_from_steamcmd(appid: int, payload: dict) -> Dict[int, DepotInfo]:
    """Build the depot map from an ``api.steamcmd.net/v1/info/<appid>`` body.

    Upstream parses the binary ``appinfo.vdf`` for this.  We already query the
    SteamCMD API in three other places and it hands the same fields over as
    JSON, so there is no reason to carry a second VDF parser.
    """
    result: Dict[int, DepotInfo] = {}
    try:
        depots = (payload or {}).get("data", {}).get(str(appid), {}).get("depots", {})
    except AttributeError:
        return result
    if not isinstance(depots, dict):
        return result

    for raw_id, node in depots.items():
        depot_id = positive_integer(raw_id)
        if not depot_id or not isinstance(node, dict):
            continue

        gid = None
        public = node.get("manifests", {})
        if isinstance(public, dict):
            entry = public.get("public")
            if isinstance(entry, dict):
                gid = normalize_decimal(entry.get("gid"))
            elif entry is not None:
                gid = normalize_decimal(entry)

        dlcappid = positive_integer(node.get("dlcappid"))
        config = node.get("config") if isinstance(node.get("config"), dict) else {}
        oslist = str(config.get("oslist", "") or "")

        if gid:
            kind = "dlc" if dlcappid else "base"
        else:
            kind = "virtual_dlc" if dlcappid else "unknown"

        result[depot_id] = DepotInfo(
            depot_id=depot_id,
            gid=gid,
            dlcappid=dlcappid,
            oslist=oslist,
            kind=kind,
            relevant=(kind == "virtual_dlc") or _os_is_relevant(oslist),
        )
    return result


@dataclass
class Evaluation:
    usable: bool
    reason: str = ""
    result: MergeResult = field(default_factory=MergeResult)
    sources: List[SourceBundle] = field(default_factory=list)
    depots: Dict[int, DepotInfo] = field(default_factory=dict)
    current_gids: Dict[int, str] = field(default_factory=dict)
    base_key_count: int = 0
    dlc_key_count: int = 0
    other_key_count: int = 0


def evaluate(
    appid: int,
    sources: Sequence[SourceBundle],
    depots: Optional[Dict[int, DepotInfo]] = None,
) -> Evaluation:
    """Merge the sources and decide whether the outcome can actually install.

    Failure reasons, so the UI can say something better than "no APIs":
      ``no_usable_game_lua`` — nothing came back with parseable content
      ``wrong_app``          — sources answered, but never declared this appid
      ``no_usable_base_key`` — declared the app but brought no base depot key
    """
    resolved_appid = positive_integer(appid)
    if not resolved_appid:
        return Evaluation(usable=False, reason="wrong_app")

    depots = depots or {}
    current_gids = {
        depot_id: info.gid for depot_id, info in depots.items() if info.gid
    }

    prepared: List[SourceBundle] = []
    has_app_declaration = False
    for source in sources:
        parsed = source.ensure_parsed()
        if parsed.is_empty():
            continue
        # A source is "exact" for a depot when the gid it shipped is the one
        # Steam currently publishes; that outranks vote count on key conflicts.
        for depot, gid in parsed.manifests.items():
            if current_gids.get(depot) == gid:
                source.exact_current.add(depot)
        prepared.append(source)
        if resolved_appid in parsed.bare or resolved_appid in parsed.keys:
            has_app_declaration = True

    if not prepared:
        return Evaluation(usable=False, reason="no_usable_game_lua",
                          depots=depots, current_gids=current_gids)

    merged = merge_sources(resolved_appid, prepared)

    base_keys = dlc_keys = other_keys = 0
    for depot in merged.keys:
        info = depots.get(depot)
        if info and info.kind == "base" and info.relevant:
            base_keys += 1
        elif info and info.kind == "dlc":
            dlc_keys += 1
        else:
            other_keys += 1

    known_base_count = sum(1 for info in depots.values() if info.kind == "base")
    if known_base_count > 0:
        usable = has_app_declaration and base_keys > 0
    else:
        # No depot info at all (SteamCMD down, or an app it does not know):
        # fall back to "any key is better than nothing".
        usable = has_app_declaration and bool(merged.keys)

    reason = ""
    if not has_app_declaration:
        reason = "wrong_app"
    elif not usable:
        reason = "no_usable_base_key"

    return Evaluation(
        usable=usable,
        reason=reason,
        result=merged,
        sources=prepared,
        depots=depots,
        current_gids=current_gids,
        base_key_count=base_keys,
        dlc_key_count=dlc_keys,
        other_key_count=other_keys,
    )
