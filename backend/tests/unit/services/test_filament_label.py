"""Filament label resolver: one name for a printer tray and a 3MF slot."""

import pytest

from backend.app.core.catalog_defaults import DEFAULT_COLOR_CATALOG
from backend.app.models.color_catalog import ColorCatalogEntry
from backend.app.models.local_preset import LocalPreset
from backend.app.services.filament_label import (
    ColorCandidate,
    LabelLookups,
    add_labels_to_requirements,
    finish_from_preset_name,
    load_label_lookups,
    resolve_label,
)
from backend.app.utils.preset_names import BUILTIN_FILAMENT_NAMES

_COLORS = {
    "ffffff": [
        ColorCandidate("Jade White", "Bambu Lab", "PLA Basic", True),
        ColorCandidate("Ivory White", "Bambu Lab", "PLA Matte", True),
        ColorCandidate("White", "Bambu Lab", "PLA Silk", True),
    ],
    "f4a925": [ColorCandidate("Gold", "Bambu Lab", "PLA Silk", True)],
}
_LOOKUPS = LabelLookups(preset_names=BUILTIN_FILAMENT_NAMES, colors=_COLORS)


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
        # Unknown ID shows the ID; empty ID leaves the finish out. With no finish to pick
        # on, the catalogue falls back to its priority order, as /colors/by-material does.
        ("PLA", "GFA99", "#FFFFFF", "PLA GFA99 Jade White"),
        ("PLA", "", "#FFFFFF", "PLA Jade White"),
        ("PLA", None, "#FFFFFF", "PLA Jade White"),
        # Alpha 00 is clear, whatever the RGB.
        ("PETG", "GFG00", "FFFFFF00", "PETG Basic Clear"),
        ("PETG", "GFG00", "00000000", "PETG Basic Clear"),
        # No catalogue entry: the hex. 3MF Bambu Gold differs from the catalogue's.
        ("PLA", "GFA05", "#E5B03D", "PLA Silk #E5B03D"),
        ("PLA", "GFA05", "E5B03DFF", "PLA Silk #E5B03D"),
        ("PLA", "GFA05", "#F4A925", "PLA Silk Gold"),
        # No colour given.
        ("PLA", "GFA01", "", "PLA Matte"),
        # PA-CF, PA12-CF and PAHT-CF are one family.
        ("PA12-CF", "", "#F4A925", "PA-CF Gold"),
        ("PAHT-CF", "", "#F4A925", "PA-CF Gold"),
        ("PA-CF", "", "#F4A925", "PA-CF Gold"),
        # Nothing loaded.
        ("", "", "00000000", ""),
        (None, None, None, ""),
    ],
)
def test_resolve_label(family, idx, color, expected):
    assert resolve_label(family, idx, color, _LOOKUPS) == expected


def test_label_never_contains_a_vendor():
    for idx in BUILTIN_FILAMENT_NAMES:
        label = resolve_label("PLA", idx, "#FFFFFF", _LOOKUPS)
        for vendor in ("Bambu", "Generic", "PolyLite", "PolyTerra", "eSUN", "Overture", "Fiberon"):
            assert vendor.lower() not in label.lower(), (idx, label)


@pytest.mark.parametrize(
    ("preset", "finish"),
    [
        ("Bambu PLA Matte", "Matte"),
        ("Bambu PLA Silk+", "Silk+"),
        ("Bambu PLA Basic", "Basic"),
        ("Overture Matte PLA", "Matte"),
        ("Generic PLA High Speed", "High Speed"),
        ("Bambu PLA-CF", ""),
        ("Bambu PETG HF", "HF"),
        ("Bambu Support For PA/PET", "Support For"),
        ("Bambu PLA Matte @Bambu Lab H2D 0.4 nozzle", "Matte"),
    ],
)
def test_finish_from_preset_name(preset, finish):
    assert finish_from_preset_name(preset) == finish


@pytest.mark.asyncio
async def test_lookup_layers_and_same_label_for_tray_and_slot(db_session):
    for manufacturer, name, hex_color, material in DEFAULT_COLOR_CATALOG:
        db_session.add(
            ColorCatalogEntry(
                manufacturer=manufacturer, color_name=name, hex_color=hex_color, material=material, is_default=True
            )
        )
    db_session.add(
        LocalPreset(
            name="Bambu PLA Matte @Bambu Lab X1C",
            preset_type="filament",
            setting='{"setting_id": "GFSA99"}',
        )
    )
    await db_session.commit()

    lookups = await load_label_lookups(
        db_session,
        ["GFA01", "GFA99", ""],
        ["#FFFFFF", "FFFFFFFF"],
        cloud_names={"GFA01": "Bambu PLA Silk"},  # cloud wins over the built-in table
    )
    assert lookups.preset_names["GFA01"] == "Bambu PLA Silk"
    assert lookups.preset_names["GFA99"] == "Bambu PLA Matte @Bambu Lab X1C"  # local, found by setting id

    lookups = await load_label_lookups(db_session, ["GFA01"], ["#FFFFFF", "FFFFFFFF"])
    tray = resolve_label("PLA", "GFA01", "FFFFFFFF", lookups)
    slot = resolve_label("PLA", "GFA01", "#FFFFFF", lookups)
    assert tray == slot == "PLA Matte Ivory White"

    reqs = [{"slot_id": 1, "type": "PLA", "color": "#FFFFFF", "tray_info_idx": "GFA00"}]
    await add_labels_to_requirements(db_session, reqs)
    assert reqs[0]["label"] == "PLA Basic Jade White"
