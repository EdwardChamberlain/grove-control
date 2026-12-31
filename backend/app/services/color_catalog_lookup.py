"""Colour-catalogue name lookup for the inventory screens (``/colors/by-material``).

Reads the ``color_catalog`` table, which users can edit. Filament labels do not use it: they read the
shipped data files (``services/filament_label``).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import NamedTuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.color_catalog import ColorCatalogEntry


class ColorCandidate(NamedTuple):
    """One colour-catalogue row for a hex."""

    name: str
    manufacturer: str | None
    material: str | None
    is_default: bool


def choose_color_name(candidates: Sequence[ColorCandidate], material: str | None) -> str | None:
    """Pick a catalogue name for one hex, preferring an entry for ``material``.

    Without a material match, Bambu Lab entries beat the rest and default entries beat
    custom ones, as ``/colors/map`` does.
    """
    named = [c for c in candidates if c.name]
    if not named:
        return None
    material_norm = (material or "").strip().lower()
    if material_norm:
        for c in named:
            if c.material and c.material.strip().lower() == material_norm:
                return c.name
    best_name: str | None = None
    best_priority = -1
    for c in named:
        priority = 0
        if c.manufacturer and c.manufacturer.strip().lower() == "bambu lab":
            priority += 2
        if c.is_default:
            priority += 1
        if priority > best_priority:
            best_name = c.name
            best_priority = priority
    return best_name


async def load_color_candidates(db: AsyncSession, rgb_keys: Iterable[str]) -> dict[str, list[ColorCandidate]]:
    """Catalogue rows for each lower-case ``rrggbb`` key, in one query."""
    keys = sorted({k for k in rgb_keys if k})
    if not keys:
        return {}
    rows = await db.execute(
        select(
            ColorCatalogEntry.color_name,
            ColorCatalogEntry.manufacturer,
            ColorCatalogEntry.material,
            ColorCatalogEntry.is_default,
            func.lower(ColorCatalogEntry.hex_color),
        ).where(func.lower(ColorCatalogEntry.hex_color).in_([f"#{k}" for k in keys]))
    )
    out: dict[str, list[ColorCandidate]] = {}
    for name, mfg, mat, is_default, hex_color in rows.all():
        if name:
            out.setdefault(hex_color.lstrip("#"), []).append(ColorCandidate(name, mfg, mat, bool(is_default)))
    return out
