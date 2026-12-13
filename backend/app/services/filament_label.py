"""One display label for a filament, whether it comes from a printer tray or a 3MF slot.

The label is ``{family} {finish} {colour}``, for example "PLA Matte Ivory White".
It is display only: matching compares the underlying fields and never the label.

- family: the material type, trimmed and upper-cased, with PA-CF / PA12-CF / PAHT-CF
  collapsed into one family.
- finish: a function of ``tray_info_idx`` alone. The preset name for the ID, minus its
  vendor word and its material words. An ID the preset table does not know is shown
  as itself; an empty ID leaves the finish out. ``tray_sub_brands`` and
  ``filament_settings_id`` are deliberately not used: they can differ between the
  printer and the 3MF for the same ID.
- colour: the colour-catalogue name for the hex and finish, "Clear" for alpha 00, or
  the ``#RRGGBB`` hex when the catalogue has no entry.

The brand is never part of the label.

``resolve_label`` is pure. The database layers (local presets, colour catalogue) are
read up front by ``load_label_lookups`` and handed in as ``LabelLookups``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.color_catalog import ColorCatalogEntry
from backend.app.models.local_preset import LocalPreset
from backend.app.utils.filament_ids import filament_id_to_setting_id
from backend.app.utils.filament_types import canonical_filament_type, is_material_name
from backend.app.utils.preset_names import BUILTIN_FILAMENT_NAMES

# The words that lead a name in the built-in table are its vendors ("Bambu PLA Matte",
# "Generic PETG", "eSUN PLA+"). Derived from the table so there is no second list.
_VENDOR_WORDS = frozenset(name.split()[0].lower() for name in BUILTIN_FILAMENT_NAMES.values() if " " in name)

CLEAR = "Clear"


class ColorCandidate(NamedTuple):
    """One colour-catalogue row for a hex."""

    name: str
    manufacturer: str | None
    material: str | None
    is_default: bool


@dataclass(frozen=True)
class LabelLookups:
    """The data ``resolve_label`` reads: preset names by ID, catalogue rows by hex."""

    preset_names: Mapping[str, str] = field(default_factory=dict)
    colors: Mapping[str, Sequence[ColorCandidate]] = field(default_factory=dict)


def normalize_hex(color: str | None) -> tuple[str, str | None]:
    """Split ``#RRGGBB``, ``RRGGBB`` or ``RRGGBBAA`` into (lower-case rgb, alpha or None).

    Returns ("", None) when there are not six hex digits to read.
    """
    text = (color or "").strip().lstrip("#")
    if len(text) < 6:
        return "", None
    alpha = text[6:8].lower() if len(text) >= 8 else None
    return text[:6].lower(), alpha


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


def finish_from_preset_name(preset_name: str) -> str:
    """Strip the vendor word and the material words from a preset name.

    "Bambu PLA Matte" -> "Matte", "Overture Matte PLA" -> "Matte", "Bambu PLA-CF" -> "".
    A printer suffix ("... @Bambu Lab H2D 0.4 nozzle") is dropped first.
    """
    words = preset_name.split(" @")[0].split()
    if len(words) > 1 and words[0].lower() in _VENDOR_WORDS:
        words = words[1:]
    return " ".join(w for w in words if not is_material_name(w))


def resolve_finish(tray_info_idx: str | None, preset_names: Mapping[str, str]) -> str:
    """Finish text for an ID: from its preset name, else the raw ID, else empty."""
    idx = (tray_info_idx or "").strip()
    if not idx:
        return ""
    name = preset_names.get(idx)
    if not name:
        return idx
    return finish_from_preset_name(name)


def resolve_family(family: str | None) -> str:
    # canonical_filament_type upper-cases but does not trim, so trim first.
    return canonical_filament_type((family or "").strip())


def resolve_color(color: str | None, material: str, colors: Mapping[str, Sequence[ColorCandidate]]) -> str:
    """Colour text: "Clear" for alpha 00, the catalogue name, else ``#RRGGBB``."""
    rgb, alpha = normalize_hex(color)
    if not rgb:
        return ""
    if alpha == "00":
        return CLEAR
    return choose_color_name(colors.get(rgb, ()), material) or f"#{rgb.upper()}"


def resolve_label(family: str | None, tray_info_idx: str | None, color: str | None, lookups: LabelLookups) -> str:
    """Build ``{family} {finish} {colour}``, leaving out any part that is empty.

    ``family`` is ``tray_type`` or the 3MF ``type``; ``color`` is ``tray_color``
    (``RRGGBBAA``) or the 3MF ``color`` (``#RRGGBB``).
    """
    fam = resolve_family(family)
    finish = resolve_finish(tray_info_idx, lookups.preset_names)
    if not fam and not finish:
        return ""  # nothing is loaded (empty tray)
    material = f"{fam} {finish}".strip()
    colour = resolve_color(color, material, lookups.colors)
    return " ".join(part for part in (fam, finish, colour) if part)


async def _local_preset_names(db: AsyncSession, ids: Sequence[str]) -> dict[str, str]:
    """Names of local filament presets whose ``setting_id`` matches one of ``ids``."""
    import json

    wanted: dict[str, str] = {}
    for fid in ids:
        wanted[filament_id_to_setting_id(fid)] = fid
        wanted[fid] = fid
    # The substring test only narrows the rows read; the exact match is made on the parsed JSON.
    rows = await db.execute(
        select(LocalPreset.name, LocalPreset.setting).where(
            LocalPreset.preset_type == "filament",
            or_(*(LocalPreset.setting.contains(f'"{sid}"') for sid in wanted)),
        )
    )
    names: dict[str, str] = {}
    for name, setting in rows.all():
        try:
            data = json.loads(setting)
        except (TypeError, ValueError):
            continue
        fid = wanted.get(data.get("setting_id", "")) if isinstance(data, dict) else None
        if fid and name:
            names.setdefault(fid, name)
    return names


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


async def load_label_lookups(
    db: AsyncSession,
    tray_info_ids: Iterable[str | None],
    colors: Iterable[str | None],
    cloud_names: Mapping[str, str] | None = None,
) -> LabelLookups:
    """Read everything ``resolve_label`` needs for a batch of filaments in two queries.

    Preset layers, first hit wins: ``cloud_names`` (the caller's cloud presets), local
    slicer profiles, then the built-in table.
    """
    ids = sorted({i.strip() for i in tray_info_ids if i and i.strip()})
    cloud = cloud_names or {}
    preset_names = {i: BUILTIN_FILAMENT_NAMES[i] for i in ids if i in BUILTIN_FILAMENT_NAMES}
    if ids:
        preset_names.update(await _local_preset_names(db, ids))
    preset_names.update({i: cloud[i] for i in ids if cloud.get(i)})
    candidates = await load_color_candidates(db, (normalize_hex(c)[0] for c in colors))
    return LabelLookups(preset_names=preset_names, colors=candidates)


async def add_labels_to_requirements(
    db: AsyncSession,
    filaments: list[dict],
    cloud_names: Mapping[str, str] | None = None,
) -> None:
    """Set ``label`` on each 3MF filament requirement dict, in place."""
    lookups = await load_label_lookups(
        db,
        (f.get("tray_info_idx") for f in filaments),
        (f.get("color") for f in filaments),
        cloud_names,
    )
    for f in filaments:
        f["label"] = resolve_label(f.get("type"), f.get("tray_info_idx"), f.get("color"), lookups)
