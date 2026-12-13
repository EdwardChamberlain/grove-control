"""One display label for a filament, whether it comes from a printer tray or a 3MF slot.

The label is ``{family} {finish} {colour}``, for example "PLA Matte Ivory White".
It is display only: matching compares the underlying fields and never the label.

- family: the material type, trimmed and upper-cased, with PA-CF / PA12-CF / PAHT-CF
  collapsed into one family.
- finish: a function of ``tray_info_idx`` and the family: from the hand-written table
  ``FILAMENT_FINISH`` (one entry per built-in preset ID), left out when it is a word of
  the family name already ("PLA-CF" + "CF" is just "PLA-CF"). An ID not in the table, such
  as a custom or cloud preset, is shown as itself; an empty ID leaves the finish out.
  There are no local-profile or cloud lookups, so the label never depends on who asks
  or on what has been imported. ``tray_sub_brands`` and ``filament_settings_id`` are
  deliberately not used: they can differ between the printer and the 3MF for the same ID.
- colour: the colour-catalogue name for the hex and finish, "Clear" for alpha 00, or
  the ``#RRGGBB`` hex when the catalogue has no entry. Never guessed: a name is used
  only for a row whose material is exactly "{family} {finish}", so an empty or unknown
  ID, or a finish with no row, shows the hex.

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
from backend.app.utils.filament_types import canonical_filament_type
from backend.app.utils.preset_names import FILAMENT_FINISH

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


def exact_color_name(candidates: Sequence[ColorCandidate], material: str) -> str | None:
    """Catalogue name for a row whose material is exactly ``material``, else None.

    Bambu names each of its colours uniquely, so Bambu Lab rows win when there are any.
    Otherwise (third-party and Generic IDs) any manufacturer's matching rows are used.
    Among the rows left, ``choose_color_name`` takes Bambu Lab rows first, then default
    entries, then the first one listed.
    """
    wanted = material.strip().lower()
    rows = [c for c in candidates if c.name and (c.material or "").strip().lower() == wanted]
    bambu = [c for c in rows if (c.manufacturer or "").strip().lower() == "bambu lab"]
    return choose_color_name(bambu or rows, material)


def visible_finish(family: str, finish: str) -> str:
    """The finish to show and to look colours up by.

    A finish that is already a word of the family name ("CF" in PLA-CF, "GF" in ABS-GF,
    "Aero" in ASA-AERO) adds nothing, and the catalogue's material for those is just the
    family ("PLA-CF"), so it is dropped. The table keeps the full finish, which is what
    keeps IDs of one family distinct whichever type a printer reports.
    """
    if finish.lower() in {token.lower() for token in family.split("-")}:
        return ""
    return finish


def resolve_finish(tray_info_idx: str | None) -> str:
    """Finish text for an ID: from the table, else the raw ID, else empty."""
    idx = (tray_info_idx or "").strip()
    if not idx:
        return ""
    return FILAMENT_FINISH.get(idx, idx)


def resolve_family(family: str | None) -> str:
    # canonical_filament_type upper-cases but does not trim, so trim first.
    return canonical_filament_type((family or "").strip())


def resolve_color(color: str | None, material: str | None, colors: Mapping[str, Sequence[ColorCandidate]]) -> str:
    """Colour text: "Clear" for alpha 00, the exact catalogue name, else ``#RRGGBB``.

    ``material`` is None when the filament has no usable finish identity (empty ID),
    which never looks up a name.
    """
    rgb, alpha = normalize_hex(color)
    if not rgb:
        return ""
    if alpha == "00":
        return CLEAR
    name = exact_color_name(colors.get(rgb, ()), material) if material else None
    return name or f"#{rgb.upper()}"


def resolve_label(family: str | None, tray_info_idx: str | None, color: str | None, lookups: LabelLookups) -> str:
    """Build ``{family} {finish} {colour}``, leaving out any part that is empty.

    ``family`` is ``tray_type`` or the 3MF ``type``; ``color`` is ``tray_color``
    (``RRGGBBAA``) or the 3MF ``color`` (``#RRGGBB``). The result depends only on the
    arguments and the database contents, never on who asks or on process caches.
    """
    fam = resolve_family(family)
    has_id = bool((tray_info_idx or "").strip())
    finish = visible_finish(fam, resolve_finish(tray_info_idx))
    if not fam and not has_id:
        return ""  # nothing is loaded (empty tray)
    material = f"{fam} {finish}".strip() if has_id else None
    colour = resolve_color(color, material, lookups.colors)
    return " ".join(part for part in (fam, finish, colour) if part)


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
