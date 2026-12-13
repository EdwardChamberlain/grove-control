"""Filament label resolver: one name for a printer tray and a 3MF slot."""

import pytest

from backend.app.core.catalog_defaults import DEFAULT_COLOR_CATALOG
from backend.app.models.color_catalog import ColorCatalogEntry
from backend.app.services.filament_label import (
    ColorCandidate,
    LabelLookups,
    add_labels_to_requirements,
    load_label_lookups,
    resolve_label,
)
from backend.app.utils.filament_types import canonical_filament_type, printer_filament_type
from backend.app.utils.preset_names import BUILTIN_FILAMENT_NAMES, FILAMENT_FINISH

_COLORS = {
    "ffffff": [
        ColorCandidate("Jade White", "Bambu Lab", "PLA Basic", True),
        ColorCandidate("Ivory White", "Bambu Lab", "PLA Matte", True),
        ColorCandidate("White", "Bambu Lab", "PLA Silk", True),
    ],
    "f4a925": [ColorCandidate("Gold", "Bambu Lab", "PLA Silk", True)],
}
_LOOKUPS = LabelLookups(colors=_COLORS)


@pytest.mark.parametrize(
    ("family", "idx", "color", "expected"),
    [
        # Same filament from a tray (RRGGBBAA) and a 3MF slot (#RRGGBB) reads the same.
        ("PLA", "GFA01", "FFFFFFFF", "PLA Matte Ivory White"),
        ("PLA", "GFA01", "#FFFFFF", "PLA Matte Ivory White"),
        ("PLA", "GFA00", "FFFFFFFF", "PLA Basic Jade White"),
        ("PLA", "GFA05", "#FFFFFF", "PLA Silk White"),
        # Family is trimmed and upper-cased.
        (" pla ", "GFA05", "#FFFFFF", "PLA Silk White"),
        # Unknown ID shows the ID; empty ID leaves the finish out. Colour is never guessed
        # from another material or finish: no exact catalogue row means the hex.
        ("PLA", "P1234", "#FFFFFF", "PLA P1234 #FFFFFF"),
        ("PETG", "GFG99", "#FFFFFF", "PETG #FFFFFF"),
        ("PLA", "GFA11", "#000000", "PLA Aero #000000"),
        ("PLA", "GFA99", "#FFFFFF", "PLA GFA99 #FFFFFF"),
        ("PLA", "", "#FFFFFF", "PLA #FFFFFF"),
        ("PLA", None, "#FFFFFF", "PLA #FFFFFF"),
        # Alpha 00 is clear, whatever the RGB.
        ("PETG", "GFG00", "FFFFFF00", "PETG Basic Clear"),
        ("PETG", "GFG00", "00000000", "PETG Basic Clear"),
        # No catalogue entry: the hex. 3MF Bambu Gold differs from the catalogue's.
        ("PLA", "GFA05", "#E5B03D", "PLA Silk #E5B03D"),
        ("PLA", "GFA05", "E5B03DFF", "PLA Silk #E5B03D"),
        ("PLA", "GFA05", "#F4A925", "PLA Silk Gold"),
        # Hex must be exactly 6 digits (or 8 with alpha); anything else is no colour.
        ("PLA", "GFA01", "#GGGGGG", "PLA Matte"),
        ("PLA", "GFA01", "FFFFFF0", "PLA Matte"),
        ("PLA", "GFA01", "zzzzzz", "PLA Matte"),
        # No colour given.
        ("PLA", "GFA01", "", "PLA Matte"),
        # PA-CF, PA12-CF and PAHT-CF are one family.
        ("PA12-CF", "GFN03", "#F4A925", "PA-CF #F4A925"),
        ("PAHT-CF", "GFN04", "#F4A925", "PA-CF PAHT #F4A925"),
        ("PA-CF", "GFN98", "#F4A925", "PA-CF Generic #F4A925"),
        # Nothing loaded.
        ("", "", "00000000", ""),
        (None, None, None, ""),
    ],
)
def test_resolve_label(family, idx, color, expected):
    assert resolve_label(family, idx, color, _LOOKUPS) == expected


# Awkward finishes: the readable text chosen for presets whose name does not reduce to one word.
@pytest.mark.parametrize(
    ("family", "idx", "expected"),
    [
        ("TPU", "GFU02", "TPU for AMS #000000"),
        ("TPU", "GFU98", "TPU Generic for AMS #000000"),
        ("TPU", "GFU01", "TPU 95A #000000"),
        ("PLA", "GFS02", "PLA Support for PLA #000000"),
        ("PE", "GFP99", "PE #000000"),
        ("PAHT-CF", "GFN04", "PA-CF PAHT #000000"),
        ("PA12-CF", "GFL52", "PA-CF PA12 #000000"),
        ("PA6-CF", "GFN05", "PA6-CF #000000"),
        ("PLA", "GFL95", "PLA High Speed #000000"),
        ("PLA", "GFA06", "PLA Silk+ #000000"),
        ("PLA", "P4d64437", "PLA P4d64437 #000000"),
    ],
)
def test_awkward_labels(family, idx, expected):
    assert resolve_label(family, idx, "#000000", _LOOKUPS) == expected


def test_every_builtin_id_has_a_finish_and_no_stray_entries():
    assert set(FILAMENT_FINISH) == set(BUILTIN_FILAMENT_NAMES)


# Families the generic type reducer cannot read out of a preset name.
_FAMILY_OVERRIDES = {
    "GFL53": "PA612-CF",
    "GFS00": "SUPPORT",
    "GFS01": "SUPPORT",
    "GFS02": "SUPPORT",
    "GFS03": "SUPPORT",
    "GFS05": "SUPPORT",
    "GFS06": "SUPPORT",
}


def test_no_two_builtin_ids_read_the_same():
    seen: dict[tuple[str, str], str] = {}
    for idx, name in BUILTIN_FILAMENT_NAMES.items():
        family = _FAMILY_OVERRIDES.get(idx) or canonical_filament_type(printer_filament_type(name))
        key = (family, FILAMENT_FINISH[idx].lower())
        assert key not in seen, f"{idx} ({name}) reads the same as {seen[key]}: {key}"
        seen[key] = idx


def test_finish_never_starts_or_ends_with_a_dangling_word():
    for idx, finish in FILAMENT_FINISH.items():
        words = finish.split()
        assert finish == finish.strip(), idx
        if words:
            assert words[-1].lower() not in {"for", "and", "with"}, (idx, finish)


@pytest.mark.asyncio
async def test_colour_lookup_and_same_label_for_tray_and_slot(db_session):
    for manufacturer, name, hex_color, material in DEFAULT_COLOR_CATALOG:
        db_session.add(
            ColorCatalogEntry(
                manufacturer=manufacturer, color_name=name, hex_color=hex_color, material=material, is_default=True
            )
        )
    await db_session.commit()

    lookups = await load_label_lookups(db_session, ["#FFFFFF", "FFFFFFFF", None])
    tray = resolve_label("PLA", "GFA01", "FFFFFFFF", lookups)
    slot = resolve_label("PLA", "GFA01", "#FFFFFF", lookups)
    assert tray == slot == "PLA Matte Ivory White"

    reqs = [{"slot_id": 1, "type": "PLA", "color": "#FFFFFF", "tray_info_idx": "GFA00"}]
    await add_labels_to_requirements(db_session, reqs)
    assert reqs[0]["label"] == "PLA Basic Jade White"
