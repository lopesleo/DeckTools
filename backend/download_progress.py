"""Pure helpers for download progress, error codes and per-download logs.

No filesystem, no network: ``downloads.py`` does the I/O.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence

ERROR_PREFIX = "dl_error:"


def error_code(code: str, detail: object = "") -> str:
    """Encode a failure the UI translates: ``dl_error:<code>:<detail>``.

    ``detail`` is shown as-is after the translated sentence (a depot id, the
    names of the sources involved...).  The code must not contain ':'.
    """
    text = str(detail or "").replace("\n", " ").strip()
    return f"{ERROR_PREFIX}{code}:{text[:200]}"


def parse_error(error: str) -> Optional[tuple]:
    """(code, detail) of an encoded error, or None for a free-form one."""
    if not isinstance(error, str) or not error.startswith(ERROR_PREFIX):
        return None
    code, _, detail = error[len(ERROR_PREFIX):].partition(":")
    return (code, detail) if code else None


def depot_weights(depots: Sequence[dict], sizes: Dict[int, int]) -> List[float]:
    """Weight of each depot in the overall bar: its size, or the average.

    A depot without a known size gets the average of the known ones, so one
    missing size does not make a 30 GB depot and a 2 MB one count the same.
    """
    known = [sizes.get(int(d.get("depot", 0)), 0) for d in depots]
    positive = [s for s in known if s > 0]
    fallback = (sum(positive) / len(positive)) if positive else 1.0
    return [float(s) if s > 0 else fallback for s in known]


def overall_percent(weights: Sequence[float], index: int, depot_percent: float) -> float:
    """Percent of the whole download, given the current depot's percent."""
    total = sum(weights)
    if total <= 0 or not 0 <= index < len(weights):
        return 0.0
    pct = min(max(float(depot_percent), 0.0), 100.0)
    done = sum(weights[:index]) + weights[index] * pct / 100.0
    return round(min(done / total * 100.0, 100.0), 1)


class MonotonicPercent:
    """A percent that never goes backwards (retries, source switches)."""

    def __init__(self) -> None:
        self.value = 0.0

    def update(self, percent: float) -> float:
        if percent > self.value:
            self.value = min(float(percent), 100.0)
        return self.value


def logs_to_prune(names: Sequence[str], keep: int) -> List[str]:
    """Which ``download_<appid>.log`` files to delete, oldest first.

    ``names`` must already be sorted oldest to newest (by mtime).
    """
    logs = [n for n in names if n.startswith("download_") and n.endswith(".log")]
    excess = len(logs) - keep
    return logs[:excess] if excess > 0 else []
