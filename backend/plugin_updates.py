"""Check DeckTools' published stable release for a newer installable ZIP."""

from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path

from http_client import ensure_http_client
from paths import get_plugin_dir

_RELEASE_URL = "https://github.com/lopesleo/DeckTools/releases"
_LATEST_API = "https://api.github.com/repos/lopesleo/DeckTools/releases/latest"
_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
_lock = asyncio.Lock()
_cached: dict = {}
_next_check = 0.0


def available_update(installed: str, release: dict) -> dict:
    result = {"success": True, "installed": installed, "available": False}
    tag = release.get("tag_name")
    current = _VERSION.fullmatch(installed)
    latest = _VERSION.fullmatch(tag) if isinstance(tag, str) else None
    if not current or not latest or release.get("draft") or release.get("prerelease"):
        return result
    if tuple(map(int, latest.groups())) <= tuple(map(int, current.groups())):
        return result
    asset_url = f"{_RELEASE_URL}/download/{tag}/DeckTools.zip"
    if not any(asset.get("browser_download_url") == asset_url for asset in release.get("assets", [])):
        return result
    return {**result, "available": True, "latest": tag, "releaseUrl": f"{_RELEASE_URL}/tag/{tag}"}


async def check_plugin_update() -> dict:
    global _cached, _next_check
    async with _lock:
        if time.monotonic() < _next_check:
            return _cached
        try:
            package = Path(get_plugin_dir()) / "package.json"
            installed = json.loads(package.read_text(encoding="utf-8"))["version"]
            client = await ensure_http_client("DeckTools releases")
            response = await client.get(_LATEST_API, timeout=8)
            if response.status_code == 404:
                _cached = available_update(installed, {})
            else:
                response.raise_for_status()
                _cached = available_update(installed, response.json())
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            _cached = {"success": False}
        _next_check = time.monotonic() + (3600 if _cached["success"] else 300)
        return _cached
