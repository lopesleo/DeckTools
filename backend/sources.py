"""Pure rules about manifest sources (the entries of api.json).

Which built-in a source is, whether it is locked for lack of a credential,
how to read a probe or a failed download, and the edits Settings can make to
the source list.  No filesystem, no network: callers in ``api_manifest.py``
and ``downloads.py`` do the I/O.

Source identities, URL validation and the limit classifier are adapted from
luatools-moon (https://github.com/swwayps/luatools-moon), ``api_manifest.lua``
and ``source_limits.lua``, licensed AGPL-3.0.  This file is distributed under
the same license; see LICENSE.
"""

from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qsl, urlsplit

HUBCAP_HOSTS = ("hubcapmanifest.com", "morrenus.xyz")

# URL fragment -> built-in id.  Built-ins can be disabled and reordered but
# not removed, so a user cannot lose them by accident.
_BUILTIN_MARKERS = (
    ("hubcapmanifest.com", "hubcap"),
    ("morrenus.xyz", "hubcap"),
    ("generator.ryuu.lol", "ryuu_cookie"),
    ("167.235.229.108", "ryuu"),
    ("sushi-dev55", "sushi"),
    ("sb_manifest_db", "spinoza"),
    ("twentytwocloud.com", "twentytwo"),
)

LOCK_MISSING_KEY = "missing_key"
LOCK_MISSING_COOKIE = "missing_cookie"


# ---------------------------------------------------------------------------
# Identity and credentials
# ---------------------------------------------------------------------------

def builtin_id(api: Dict[str, Any]) -> str:
    """Built-in id of a source, or "" for a user-added one."""
    if not isinstance(api, dict) or api.get("custom"):
        return ""
    url = str(api.get("url", "")).lower()
    for marker, ident in _BUILTIN_MARKERS:
        if marker in url:
            return ident
    return ""


def hubcap_key(api: Dict[str, Any]) -> str:
    """The api_key carried in a Hubcap URL, or ""."""
    url = str((api or {}).get("url", ""))
    if not any(host in url.lower() for host in HUBCAP_HOSTS):
        return ""
    for key, value in parse_qsl(urlsplit(url).query, keep_blank_values=True):
        if key == "api_key":
            return value.strip()
    return ""


def credential_lock(api: Dict[str, Any], has_ryuu_cookie: bool) -> str:
    """Why a source cannot be used without the user doing something, or ""."""
    ident = builtin_id(api)
    if ident == "hubcap" and not hubcap_key(api):
        return LOCK_MISSING_KEY
    if ident == "ryuu_cookie" and not has_ryuu_cookie:
        return LOCK_MISSING_COOKIE
    return ""


def redact_url(url: str) -> str:
    """URL safe to show or log: credentials in the query are masked."""
    text = str(url or "")
    return re.sub(r"((?:api_key|auth|token|key)=)[^&#]*", r"\1***", text,
                  flags=re.IGNORECASE)


# ---------------------------------------------------------------------------
# Reading responses
# ---------------------------------------------------------------------------

def classify_limit(status: Any, body: Any) -> str:
    """"daily_limit" | "rate_limited" | "quota_exhausted" | "" for a response.

    HTTP 429 always means "too fast"; a daily quota is only reported when the
    body says so.
    """
    try:
        code = int(status)
    except (TypeError, ValueError):
        code = 0
    if code == 429:
        return "rate_limited"

    raw = str(body or "").lower()
    usage = re.search(r"[\"']?daily[_\s-]*usage[\"']?\s*:\s*(\d+)", raw)
    limit = re.search(r"[\"']?daily[_\s-]*limit[\"']?\s*:\s*(\d+)", raw)
    if usage and limit and int(limit.group(1)) > 0 \
            and int(usage.group(1)) >= int(limit.group(1)):
        return "daily_limit"

    text = re.sub(r"\s+", " ", re.sub(r"[_\-./]+", " ", raw))
    exhausted = any(word in text for word in ("reached", "exceeded", "exhausted", "used up"))
    if exhausted and any(phrase in text for phrase in
                         ("daily limit", "daily download limit", "daily quota")):
        return "daily_limit"
    if "too many requests" in text or ("rate limit" in text and exhausted):
        return "rate_limited"
    if "quota" in text and exhausted:
        return "quota_exhausted"
    return ""


def classify_probe(api: Dict[str, Any], status_code: Optional[int]) -> str:
    """Availability of a game on a source from a ``Range: bytes=0-0`` probe.

    "available" | "missing" | "unauthorized" | "rate_limited" | "error".
    """
    if status_code is None:
        return "error"
    success = int(api.get("success_code", 200) or 200)
    unavailable = int(api.get("unavailable_code", 404) or 404)
    # 206 is the normal answer to a range request; 416 means the file exists
    # but the range is unsatisfiable (an empty body), which still counts.
    if status_code in (success, 206, 416):
        return "available"
    if status_code == unavailable:
        return "missing"
    if status_code in (401, 403):
        return "unauthorized"
    if status_code == 429:
        return "rate_limited"
    return "error"


# ---------------------------------------------------------------------------
# Editing the source list (Settings)
# ---------------------------------------------------------------------------

class SourceEditError(ValueError):
    """An edit Settings asked for that is not allowed."""


def validate_source_url(url: Any) -> str:
    """Return the URL when it is a usable per-app http(s) source."""
    text = str(url or "").strip()
    if not text:
        raise SourceEditError("url_required")
    if any(ch in text for ch in "\r\n\t "):
        raise SourceEditError("url_invalid")
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SourceEditError("url_scheme")
    if "@" in parts.netloc:
        raise SourceEditError("url_invalid")
    if "<appid>" not in text:
        raise SourceEditError("url_no_appid")
    return text


def _validate_name(name: Any) -> str:
    text = re.sub(r"\s+", " ", str(name or "")).strip()
    if not text:
        raise SourceEditError("name_required")
    if len(text) > 60:
        raise SourceEditError("name_too_long")
    return text


def _validate_code(value: Any, default: int) -> int:
    if value in (None, ""):
        return default
    try:
        code = int(value)
    except (TypeError, ValueError):
        raise SourceEditError("code_invalid")
    if not 100 <= code <= 599:
        raise SourceEditError("code_invalid")
    return code


def _checked_index(api_list: List[Dict[str, Any]], index: Any) -> int:
    try:
        position = int(index)
    except (TypeError, ValueError):
        raise SourceEditError("index_invalid")
    if not 0 <= position < len(api_list):
        raise SourceEditError("index_invalid")
    return position


def add_custom(api_list: List[Dict[str, Any]], name: Any, url: Any,
               success_code: Any = None, unavailable_code: Any = None) -> List[Dict[str, Any]]:
    clean_name = _validate_name(name)
    clean_url = validate_source_url(url)
    if any(str(api.get("name", "")).strip().lower() == clean_name.lower()
           for api in api_list):
        raise SourceEditError("name_taken")
    result = copy.deepcopy(api_list)
    result.append({
        "name": clean_name,
        "url": clean_url,
        "success_code": _validate_code(success_code, 200),
        "unavailable_code": _validate_code(unavailable_code, 404),
        "enabled": True,
        "custom": True,
    })
    return result


def set_enabled(api_list: List[Dict[str, Any]], index: Any, enabled: bool) -> List[Dict[str, Any]]:
    position = _checked_index(api_list, index)
    result = copy.deepcopy(api_list)
    result[position]["enabled"] = bool(enabled)
    return result


def rename(api_list: List[Dict[str, Any]], index: Any, name: Any) -> List[Dict[str, Any]]:
    position = _checked_index(api_list, index)
    clean_name = _validate_name(name)
    if any(i != position and str(api.get("name", "")).strip().lower() == clean_name.lower()
           for i, api in enumerate(api_list)):
        raise SourceEditError("name_taken")
    result = copy.deepcopy(api_list)
    result[position]["name"] = clean_name
    return result


def remove(api_list: List[Dict[str, Any]], index: Any) -> List[Dict[str, Any]]:
    position = _checked_index(api_list, index)
    if builtin_id(api_list[position]):
        raise SourceEditError("builtin_not_removable")
    result = copy.deepcopy(api_list)
    del result[position]
    return result


def reorder(api_list: List[Dict[str, Any]], order: Any) -> List[Dict[str, Any]]:
    """Reorder by a permutation of the current indexes.

    The order of api.json is the merge priority, so a partial or duplicated
    order is rejected rather than guessed at.
    """
    try:
        positions = [int(i) for i in order]
    except (TypeError, ValueError):
        raise SourceEditError("order_invalid")
    if sorted(positions) != list(range(len(api_list))):
        raise SourceEditError("order_invalid")
    return [copy.deepcopy(api_list[i]) for i in positions]


def merge_refreshed(old_list: List[Dict[str, Any]],
                    new_list: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Apply a refreshed upstream source list without losing the user's edits.

    Kept from the old list: its order, custom sources, the enabled flag and
    name of every source, and the Hubcap key.  Built-ins upstream no longer
    ships are dropped; built-ins it added are appended.
    """
    def identity(api: Dict[str, Any]) -> str:
        return builtin_id(api) or str(api.get("url", ""))

    fresh = {}
    for api in new_list:
        if isinstance(api, dict) and api.get("url"):
            fresh.setdefault(identity(api), api)

    merged: List[Dict[str, Any]] = []
    used = set()
    for old in old_list:
        if not isinstance(old, dict):
            continue
        if old.get("custom"):
            merged.append(copy.deepcopy(old))
            continue
        ident = identity(old)
        if ident not in fresh or ident in used:
            continue
        entry = copy.deepcopy(fresh[ident])
        entry["enabled"] = bool(old.get("enabled", entry.get("enabled", False)))
        if old.get("name"):
            entry["name"] = old["name"]
        if builtin_id(old) == "hubcap" and hubcap_key(old):
            entry["url"] = old["url"]
        merged.append(entry)
        used.add(ident)

    for ident, api in fresh.items():
        if ident not in used:
            merged.append(copy.deepcopy(api))
            used.add(ident)
    return merged


def describe(api_list: List[Dict[str, Any]], has_ryuu_cookie: bool) -> List[Dict[str, Any]]:
    """What Settings shows for every source, enabled or not, without secrets."""
    described = []
    for index, api in enumerate(api_list):
        ident = builtin_id(api)
        described.append({
            "index": index,
            "name": str(api.get("name", "") or f"Source {index + 1}"),
            "url": redact_url(api.get("url", "")),
            "enabled": bool(api.get("enabled", False)),
            "builtinId": ident,
            "custom": not ident,
            "lockReason": credential_lock(api, has_ryuu_cookie),
        })
    return described


def normalize_ryuu_cookie(raw: str) -> str:
    """``session=<value>`` from whatever the user pasted, or "" if none is found.

    Accepts what DevTools tends to copy: a full ``Cookie:`` header with other
    sites' cookies, ``session=...`` alone, or the bare value.  Only the Ryuu
    session is kept, so third-party cookies are never stored or sent.
    """
    text = str(raw or "").strip()
    if text.lower().startswith("cookie:"):
        text = text[len("cookie:"):].strip()
    if not text or "\n" in text or "\r" in text:
        return ""
    if "=" in text:
        for part in text.split(";"):
            name, _, value = part.strip().partition("=")
            if name.strip() == "session" and value.strip():
                return "session=" + value.strip()
        return ""
    if any(ch.isspace() for ch in text) or ";" in text:
        return ""
    return "session=" + text
