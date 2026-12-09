"""Online Fix from the perondepot mirror, matched by game name (pure + cache).

Adapted from luatools-moon ``plugin/backend/onlinefix.lua``
(https://github.com/swwayps/luatools-moon, AGPL-3.0).

The mirror (https://api.perondepot.xyz/all/) is an nginx autoindex of .rar
files named::

    <Game Name> по сети - <code>_Fix_Repair_<Store>[_Vn]_Generic.rar

("по сети" = "over network").  There is no appid index, so a fix is found by
the game's Steam name, normalised to absorb punctuation, case, trademarks and
the GTA naming of the mirror.
"""

from __future__ import annotations

import re
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote

INDEX_URL = "https://api.perondepot.xyz/all/"
INDEX_HOST = "api.perondepot.xyz"
INDEX_TTL = 600        # seconds a cached index stays fresh
INDEX_BUDGET = 12      # seconds of wall clock one lookup may spend on the network
INDEX_TIMEOUT = 6      # seconds per attempt

_MARKER = "по сети"
_HREF_RE = re.compile(r'href="([^"]*?\.rar)"')
_WORD_RE = re.compile(r"[a-z0-9]+")
_ROMANS = {"i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6"}


def url_decode(text: Any) -> str:
    return unquote(text) if isinstance(text, str) else ""


def normalize(name: Any) -> str:
    """Lowercase ASCII words joined; GTA abbreviations expanded."""
    if not isinstance(name, str):
        return ""
    words = _WORD_RE.findall(name.lower())
    if not words:
        return ""
    gta = words[0] == "gta" or words[:3] == ["grand", "theft", "auto"]
    if not gta:
        return "".join(words)
    out = ["grand", "theft", "auto"]
    rest = words[1:] if words[0] == "gta" else words[3:]
    for i, word in enumerate(rest):
        nxt = rest[i + 1] if i + 1 < len(rest) else ""
        if word == "the":
            continue  # articles vary between Steam and the mirror
        if word == "sa":
            out += ["san", "andreas"]
        elif word == "de":
            out += ["definitive", "edition"]
        elif word == "vice" and nxt != "city":
            out += ["vice", "city"]
        else:
            out.append(_ROMANS.get(word, word))
    return "".join(out)


def clean_name(decoded: str) -> str:
    """Game name from a decoded "<name>[ по сети| Online] - <code>....rar"."""
    text = re.sub(r"\.rar$", "", decoded)
    cut = text.rfind(" - ")  # the code never contains " - "
    if cut != -1:
        text = text[:cut]
    marker = text.find(_MARKER)
    if marker != -1:
        text = text[:marker]
    else:
        text = re.sub(r"\s+[Oo]nline\s*$", "", text)
    return text.strip()


def parse_index(html: Any) -> List[Dict[str, str]]:
    """[{name, href}] for every .rar link; href stays percent-encoded."""
    out = []
    if not isinstance(html, str):
        return out
    for href in _HREF_RE.findall(html):
        if "/" in href.strip("/") or href.startswith(".."):
            continue
        name = clean_name(url_decode(href))
        if name:
            out.append({"name": name, "href": href})
    return out


def find_fix(html: Any, game_name: Any) -> Optional[Dict[str, str]]:
    """The mirror entry whose normalised name equals the game's, or None."""
    target = normalize(game_name)
    if not target:
        return None
    for entry in parse_index(html):
        if normalize(entry["name"]) == target:
            return entry
    return None


def fix_url(entry: Dict[str, str]) -> str:
    return INDEX_URL + entry["href"]


async def fetch_index(
    get: Optional[Callable[[str, float], Awaitable[Tuple[int, str]]]],
    read: Callable[[], Optional[Dict[str, Any]]],
    write: Callable[[str], None],
    now: Callable[[], float] = time.time,
    ttl: float = INDEX_TTL,
    budget: float = INDEX_BUDGET,
) -> Tuple[Optional[str], str]:
    """(body, origin): a fresh cache, then the network within a time budget,
    then a stale cache.  origin is cache | network | stale | unavailable.

    ``get(url, timeout)`` returns (status, body).  The mirror's response time
    varies wildly (0.3 s to 23 s), so a slow answer must never hang the menu.
    """
    cached = read() or None
    started = now()
    if (isinstance(cached, dict) and cached.get("body")
            and isinstance(cached.get("at"), (int, float)) and started - cached["at"] < ttl):
        return cached["body"], "cache"
    if get is not None:
        for _ in range(3):  # also caps instant failures, which never use the budget up
            try:
                status, body = await get(INDEX_URL, INDEX_TIMEOUT)
            except Exception:
                status, body = 0, ""
            if status == 200 and body:
                write(body)
                return body, "network"
            if now() - started >= budget:
                break
    if isinstance(cached, dict) and cached.get("body"):
        return cached["body"], "stale"
    return None, "unavailable"
