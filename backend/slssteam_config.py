"""
SLSsteam ``config.yaml`` management.

Provides helpers to read, update, and query the SLSsteam configuration
stored at ``~/.config/SLSsteam/config.yaml``.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Optional

from paths import get_slssteam_config_path, get_slssteam_config_dir

try:
    import decky  # type: ignore
    logger = decky.logger
except ImportError:
    import logging
    logger = logging.getLogger("decktools")


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _read_yaml(path: str) -> Dict[str, Any]:
    """Minimal YAML-ish reader for SLSsteam's flat key:value config."""
    data: Dict[str, Any] = {}
    if not os.path.isfile(path):
        return data
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if ":" not in line:
                    continue
                key, _, raw_value = line.partition(":")
                key = key.strip()
                raw_value = raw_value.strip()
                if raw_value.lower() in ("yes", "true"):
                    data[key] = True
                elif raw_value.lower() in ("no", "false"):
                    data[key] = False
                else:
                    try:
                        data[key] = int(raw_value)
                    except ValueError:
                        data[key] = raw_value
    except Exception as exc:
        logger.warning(f"SLSsteam: failed to read config at {path}: {exc}")
    return data


def _write_yaml(path: str, data: Dict[str, Any]) -> None:
    """Write a flat dict back to the SLSsteam config format."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lines = []
    for key, value in data.items():
        if isinstance(value, bool):
            lines.append(f"{key}: {'yes' if value else 'no'}")
        else:
            lines.append(f"{key}: {value}")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    except Exception as exc:
        logger.warning(f"SLSsteam: failed to write config at {path}: {exc}")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def read_config() -> Dict[str, Any]:
    return _read_yaml(get_slssteam_config_path())


def write_config(data: Dict[str, Any]) -> None:
    """Set each top-level scalar in ``data``; lists and nested blocks are kept."""
    for key, value in data.items():
        set_value(key, value)


def get_value(key: str, default: Any = None) -> Any:
    return read_config().get(key, default)


def _scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def set_top_level_scalar(text: str, key: str, value: Any) -> str:
    """Set ``key: value`` at the top level of a config.yaml text, keeping everything else.

    The old writer rewrote the whole file as flat ``key: value`` pairs, which
    destroyed lists (AdditionalApps) and nested maps (DlcData, ManifestPins).
    """
    lines = text.splitlines(keepends=True)
    wanted = f"{key}: {_scalar(value)}\n"
    for i, line in enumerate(lines):
        if _is_top_key(line) and _key_of(line).lower() == key.lower():
            lines[i] = wanted
            return "".join(lines)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    return "".join(lines) + wanted


def _is_top_key(line: str) -> bool:
    return bool(line.strip()) and line[:1] not in (" ", "\t", "#", "-") and ":" in line


def _key_of(line: str) -> str:
    return line.split(":", 1)[0].strip()


def _is_body(line: str) -> bool:
    """Indented lines, list items and blank lines belong to the block above."""
    return not line.strip() or line[:1] in (" ", "\t", "-")


def replace_top_level_block(text: str, key: str, block: str) -> str:
    """Replace the top-level ``key:`` and its body with ``block`` ("" removes it)."""
    if block and not block.endswith("\n"):
        block += "\n"
    lines = text.splitlines(keepends=True)
    out, i, replaced = [], 0, False
    while i < len(lines):
        line = lines[i]
        if _is_top_key(line) and _key_of(line) == key:
            i += 1
            while i < len(lines) and _is_body(lines[i]):
                i += 1
            if block and not replaced:
                out.append(block)
            replaced = True
            continue
        out.append(line)
        i += 1
    if block and not replaced:
        if out and not out[-1].endswith("\n"):
            out[-1] += "\n"
        out.append(block)
    return "".join(out)


def top_level_block(text: str, key: str) -> str:
    """The body under a top-level ``key:`` ("" if absent)."""
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if _is_top_key(line) and _key_of(line) == key:
            body = []
            for nxt in lines[i + 1:]:
                if not _is_body(nxt):
                    break
                body.append(nxt)
            return "".join(body)
    return ""


def _edit_config_text(edit) -> None:
    path = get_slssteam_config_path()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read()
    except FileNotFoundError:
        text = ""
    new = edit(text)
    if new == text:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(new)
    os.replace(tmp, path)


def set_value(key: str, value: Any) -> None:
    _edit_config_text(lambda text: set_top_level_scalar(text, key, value))


# ---------------------------------------------------------------------------
# Convenience accessors
# ---------------------------------------------------------------------------

def is_play_not_owned_enabled() -> bool:
    return bool(get_value("PlayNotOwnedGames", False))


def set_play_not_owned(enabled: bool) -> None:
    set_value("PlayNotOwnedGames", enabled)


def config_exists() -> bool:
    return os.path.isfile(get_slssteam_config_path())


def get_sls_version() -> Optional[str]:
    return get_value("Version", None)
