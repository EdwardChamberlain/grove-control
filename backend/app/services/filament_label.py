"""One display label for a filament, whether it comes from a printer tray or a 3MF slot.

The label is ``{series name} {colour name}``, for example "Bambu PLA Matte Ivory White".
It is display only: matching compares the underlying fields and never the label.

- series name: ``tray_info_idx`` looked up in ``BUILTIN_FILAMENT_NAMES``, the one table
  of series names ("Bambu PLA Matte", "eSUN PLA+", "Generic PLA"). An ID not in the table,
  such as a custom or cloud preset, shows as "{material} {id}"; an empty ID shows the
  material alone. There are no local-profile or cloud lookups, so the label never depends
  on who asks or on what has been imported. ``tray_sub_brands`` and
  ``filament_settings_id`` are deliberately not used: they can differ between the printer
  and the 3MF for the same ID.
- colour name: Bambu series are named from ``data/bambu_filaments.json`` (OrcaSlicer's colour
  table) by exact RGBA, where the series' own name beats the generic "Clear" for alpha 00.
  Other series use the colour-catalogue name for the hex from the rows they list in
  ``FILAMENT_COLOUR_ROWS`` ("Overture Matte PLA" takes Overture's "PLA Matte" rows), with "Clear"
  for alpha 00 first. Otherwise "Clear" for alpha 00, or the ``#RRGGBB`` hex. Never guessed: the
  same hex has different names in different series, so a name comes only from the series' own
  rows. A custom or empty ID, a series with no rows, or a colour not in them shows the hex.

``resolve_label`` is pure. The colour catalogue is read up front by
``load_label_lookups`` and handed in as ``LabelLookups``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.color_catalog import ColorCatalogEntry
from backend.app.utils import bambu_filament_data
from backend.app.utils.filament_types import canonical_filament_type
from backend.app.utils.preset_names import ANY_MANUFACTURER, BUILTIN_FILAMENT_NAMES, FILAMENT_COLOUR_ROWS

CLEAR = "Clear"


class ColorCandidate(NamedTuple):
    """One colour-catalogue row for a hex."""

    name: str
    manufacturer: str | None
    material: str | None
    is_default: bool


@dataclass(frozen=True)
class LabelLookups:
    """The data ``resolve_label`` reads: catalogue rows by hex."""

    colors: Mapping[str, Sequence[ColorCandidate]] = field(default_factory=dict)


_HEX = re.compile(r"^#?([0-9a-fA-F]{6})([0-9a-fA-F]{2})?$")


def normalize_hex(color: str | None) -> tuple[str, str | None]:
    """Split ``#RRGGBB``, ``RRGGBB`` or ``RRGGBBAA`` into (lower-case rgb, alpha or None).

    Returns ("", None) for anything else, which callers treat as "no colour".
    """
    match = _HEX.match((color or "").strip())
    if not match:
        return "", None
    alpha = match.group(2)
    return match.group(1).lower(), alpha.lower() if alpha else None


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


def series_color_name(candidates: Sequence[ColorCandidate], rows_key: tuple[str, str] | None) -> str | None:
    """Catalogue name from the rows of one series, else None.

    ``rows_key`` is the series' ``(manufacturer, material)`` from ``FILAMENT_COLOUR_ROWS``;
    ``ANY_MANUFACTURER`` accepts any manufacturer. None means the series has no colour names.
    Of the rows that match, the choice does not depend on the order they arrive in: Bambu
    Lab rows first, then default entries over custom ones, then the manufacturer and the
    name alphabetically.
    """
    if rows_key is None:
        return None
    manufacturer, material = rows_key
    wanted = material.strip().lower()
    rows = [
        c
        for c in candidates
        if c.name
        and (c.material or "").strip().lower() == wanted
        and (manufacturer == ANY_MANUFACTURER or (c.manufacturer or "").strip().lower() == manufacturer.lower())
    ]
    if not rows:
        return None

    def rank(c: ColorCandidate) -> tuple[int, str, str]:
        bambu = (c.manufacturer or "").strip().lower() == "bambu lab"
        return (-(2 * bambu + bool(c.is_default)), (c.manufacturer or "").strip().lower(), c.name.lower())

    return min(rows, key=rank).name


def resolve_family(family: str | None) -> str:
    # canonical_filament_type upper-cases but does not trim, so trim first.
    return canonical_filament_type((family or "").strip())


def series_name(family: str | None, tray_info_idx: str | None) -> str:
    """Series name for an ID: from the table, else "{material} {id}", else the material alone."""
    material = resolve_family(family)
    idx = (tray_info_idx or "").strip()
    if not idx:
        return material
    return BUILTIN_FILAMENT_NAMES.get(idx) or f"{material} {idx}".strip()


def resolve_color(color: str | None, tray_info_idx: str | None, colors: Mapping[str, Sequence[ColorCandidate]]) -> str:
    """Colour text for a series: its own name for the exact colour, else "Clear" for alpha 00, else ``#RRGGBB``.

    A series with rows in the Bambu colour file (``utils/bambu_filament_data``) is named from the file by
    exact RGBA, so the series' own name wins over the generic "Clear" ("Bambu Support For PLA/PETG" at
    ``00000000`` is "Nature"); a colour the file does not have shows "Clear" at alpha 00, else the hex.
    Any other ID looks a name up in the catalogue rows of ``FILAMENT_COLOUR_ROWS``, after the alpha 00 rule.
    """
    rgb, alpha = normalize_hex(color)
    if not rgb:
        return ""
    idx = (tray_info_idx or "").strip()
    if bambu_filament_data.has_series(idx):
        name = bambu_filament_data.colour_name(idx, rgb, alpha)
        if name:
            return name
        return CLEAR if alpha == "00" else f"#{rgb.upper()}"
    if alpha == "00":
        return CLEAR
    name = series_color_name(colors.get(rgb, ()), FILAMENT_COLOUR_ROWS.get(idx))
    return name or f"#{rgb.upper()}"


def resolve_label(family: str | None, tray_info_idx: str | None, color: str | None, lookups: LabelLookups) -> str:
    """Build ``{series name} {colour name}``, leaving out any part that is empty.

    ``family`` is ``tray_type`` or the 3MF ``type``; ``color`` is ``tray_color``
    (``RRGGBBAA``) or the 3MF ``color`` (``#RRGGBB``). The result depends only on the
    arguments and the database contents, never on who asks or on process caches.
    """
    name = series_name(family, tray_info_idx)
    if not name:
        return ""  # nothing is loaded (empty tray)
    return " ".join(part for part in (name, resolve_color(color, tray_info_idx, lookups.colors)) if part)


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


async def load_label_lookups(db: AsyncSession, colors: Iterable[str | None]) -> LabelLookups:
    """Read the colour catalogue rows ``resolve_label`` needs for a batch of colours (one query)."""
    return LabelLookups(colors=await load_color_candidates(db, (normalize_hex(c)[0] for c in colors)))


async def add_labels_to_requirements(db: AsyncSession, filaments: list[dict]) -> None:
    """Set ``label`` on each 3MF filament requirement dict, in place."""
    lookups = await load_label_lookups(db, (f.get("color") for f in filaments))
    for f in filaments:
        f["label"] = resolve_label(f.get("type"), f.get("tray_info_idx"), f.get("color"), lookups)
