"""Bambu Lab colour names by series ID, read from the shipped ``data/bambu_filaments.json``.

The file is a trimmed copy of OrcaSlicer's BBL colour table (see its ``_meta`` block and
``scripts/update_bambu_filament_data.py``, which regenerates it). A series ID that has rows in the
file names its colours from the file alone: the exact RGBA first (a 6-digit colour means alpha FF),
so ``GFS05`` ``00000000`` is "Nature" and ``000000FF`` is "Black". Display only; matching never
reads this.

Rows of a single colour name that colour. Multi-colour and gradient rows list several colours; one
is used only through its first colour, and only when nothing else claims that RGBA in the series
(a single-colour row wins; two multi-colour rows that share a first colour are both skipped).
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "bambu_filaments.json"


@lru_cache(maxsize=1)
def load() -> dict[str, Any]:
    return json.loads(DATA_FILE.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _index() -> dict[str, dict[str, str]]:
    """Per series ID, RGBA (upper-case, no '#') -> the one colour name it can take."""
    out: dict[str, dict[str, str]] = {}
    for series, rows in load()["colours"].items():
        singles: dict[str, set[str]] = {}
        firsts: dict[str, set[str]] = {}
        for row in rows:
            target = singles if row["type"] == "single" and len(row["rgba"]) == 1 else firsts
            target.setdefault(row["rgba"][0], set()).add(row["name"])
        names = {rgba: next(iter(n)) for rgba, n in firsts.items() if len(n) == 1}
        names.update({rgba: next(iter(n)) for rgba, n in singles.items() if len(n) == 1})
        out[series] = names
    return out


def has_series(series_id: str | None) -> bool:
    """True when the file has colour rows for this ID (it then names the series' colours)."""
    return (series_id or "").strip() in load()["colours"]


def colour_name(series_id: str | None, rgb: str, alpha: str | None) -> str | None:
    """The file's name for ``rgb`` (6 hex digits) with ``alpha`` (2 digits, None means FF), or None."""
    names = _index().get((series_id or "").strip())
    if not names or not rgb:
        return None
    return names.get(f"{rgb}{alpha or 'FF'}".upper())
