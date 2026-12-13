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
        ("PAHT-CF", "GFN04", "#F4A925", "PA-CF #F4A925"),
        ("PA-CF", "GFN98", "#F4A925", "PA-CF #F4A925"),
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
        ("Bambu Support For PA/PET", ""),
        ("Bambu Support for ABS", ""),
        ("Bambu TPU for AMS", ""),
        ("Generic PE", ""),
        ("Bambu PAHT-CF", ""),
        ("Bambu Support W", "Support W"),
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
    )
    assert lookups.preset_names["GFA01"] == "Bambu PLA Matte"  # built-in
    assert lookups.preset_names["GFA99"] == "Bambu PLA Matte @Bambu Lab X1C"  # local, found by setting id

    lookups = await load_label_lookups(db_session, ["GFA01"], ["#FFFFFF", "FFFFFFFF"])
    tray = resolve_label("PLA", "GFA01", "FFFFFFFF", lookups)
    slot = resolve_label("PLA", "GFA01", "#FFFFFF", lookups)
    assert tray == slot == "PLA Matte Ivory White"

    reqs = [{"slot_id": 1, "type": "PLA", "color": "#FFFFFF", "tray_info_idx": "GFA00"}]
    await add_labels_to_requirements(db_session, reqs)
    assert reqs[0]["label"] == "PLA Basic Jade White"


# Labels for the built-in IDs whose finish is awkward (family collapse, support
# materials, bare materials). Family is the tray_type a printer reports for them.
_AWKWARD = [
    ("PE", "GFP99", "PE #000000"),
    ("PP", "GFP97", "PP #000000"),
    ("PPS", "GFT97", "PPS #000000"),
    ("EVA", "GFR99", "EVA #000000"),
    ("PHA", "GFR98", "PHA #000000"),
    ("PAHT-CF", "GFN04", "PA-CF #000000"),
    ("PA6-CF", "GFN05", "PA6-CF #000000"),
    ("PA12-CF", "GFL52", "PA-CF #000000"),
    ("PLA", "GFS02", "PLA #000000"),
    ("ABS", "GFS06", "ABS #000000"),
    ("TPU", "GFU02", "TPU #000000"),
    ("TPU", "GFU01", "TPU 95A #000000"),
    ("PLA", "GFA06", "PLA Silk+ #000000"),
    ("PLA", "GFL95", "PLA High Speed #000000"),
]


@pytest.mark.parametrize(("family", "idx", "expected"), _AWKWARD)
def test_awkward_builtin_labels(family, idx, expected):
    assert resolve_label(family, idx, "#000000", _LOOKUPS) == expected


def test_every_builtin_finish_is_sensible():
    from backend.app.utils.filament_types import canonical_filament_type, printer_filament_type

    for idx, name in BUILTIN_FILAMENT_NAMES.items():
        finish = finish_from_preset_name(name)
        family = canonical_filament_type(printer_filament_type(name))
        assert finish == finish.strip(), (idx, finish)
        assert finish.upper() != family, (idx, finish)
        for word in (finish.split()[:1] + finish.split()[-1:]) if finish else []:
            assert word.lower() not in {"for", "and", "with", "ams"}, (idx, finish)
        label = resolve_label(printer_filament_type(name), idx, "#000000", _LOOKUPS)
        assert label.count(family) == 1, (idx, label)


@pytest.mark.asyncio
async def test_local_preset_query_is_skipped_and_matches_exactly(db_session):
    from unittest.mock import AsyncMock, patch

    # Built-in IDs never reach the local layer.
    with patch("backend.app.services.filament_label._local_preset_names", AsyncMock(return_value={})) as local:
        await load_label_lookups(db_session, ["GFA00", "GFA01"], [])
    local.assert_awaited_once_with(db_session, [])

    # "_" is a LIKE wildcard, so the SQL filter also reads the "PX1" row; the exact JSON
    # match afterwards is what keeps it out of the result.
    db_session.add(LocalPreset(name="Mine", preset_type="filament", setting='{"setting_id": "P_1"}'))
    db_session.add(LocalPreset(name="Other", preset_type="filament", setting='{"setting_id": "PX1"}'))
    await db_session.commit()
    lookups = await load_label_lookups(db_session, ["P_1"], [])
    assert lookups.preset_names == {"P_1": "Mine"}
