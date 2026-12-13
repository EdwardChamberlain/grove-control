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
    visible_finish,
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
        ("PLA", "GFL95", "PLA High Speed #000000"),
        ("PLA", "GFA06", "PLA Silk+ #000000"),
        ("PLA", "P4d64437", "PLA P4d64437 #000000"),
    ],
)
def test_awkward_labels(family, idx, expected):
    assert resolve_label(family, idx, "#000000", _LOOKUPS) == expected


def test_every_builtin_id_has_a_finish_and_no_stray_entries():
    assert set(FILAMENT_FINISH) == set(BUILTIN_FILAMENT_NAMES)


# Families a printer might report as tray_type. The type a printer reports is not proven
# anywhere in the repo (only PCTG for GFG97 has indirect support, from the slot-type mapping
# in ConfigureAmsSlotModal.tsx), so every ID counts under its full type and, for a filled
# or foamed variant, under its base type too ("PLA-CF" and "PLA"). "*" is any family: the
# Support presets, whose type could be PLA-S, PLA, PETG, ABS, PA and so on.
_FAMILY_OVERRIDES = {
    "GFL53": {"PA612-CF", "PA-CF", "PA"},
    "GFG97": {"PCTG", "PETG"},
    **dict.fromkeys(("GFS00", "GFS01", "GFS02", "GFS03", "GFS05", "GFS06"), {"*"}),
}


def _families(idx: str) -> set[str]:
    if idx in _FAMILY_OVERRIDES:
        return _FAMILY_OVERRIDES[idx]
    family = canonical_filament_type(printer_filament_type(BUILTIN_FILAMENT_NAMES[idx]))
    return {family, family.split("-")[0]}


def _all_families() -> set[str]:
    known = {f for idx in BUILTIN_FILAMENT_NAMES for f in _families(idx)}
    return (known | {"PLA-S"}) - {"*"}


def test_no_two_builtin_ids_read_the_same_whatever_type_is_reported():
    """Compares what the user reads (the finish left after dropping family words)."""
    everywhere = _all_families()
    ids = list(BUILTIN_FILAMENT_NAMES)
    for i, a in enumerate(ids):
        for b in ids[i + 1 :]:
            fa = everywhere if "*" in _families(a) else _families(a)
            fb = everywhere if "*" in _families(b) else _families(b)
            for family in fa & fb:
                va = visible_finish(family, FILAMENT_FINISH[a]).lower()
                vb = visible_finish(family, FILAMENT_FINISH[b]).lower()
                assert va != vb, f"{a} and {b} read the same as {family}: {va!r}"


def test_unproven_ids_have_a_finish_of_their_own():
    for idx in _FAMILY_OVERRIDES:
        assert FILAMENT_FINISH[idx], idx


def test_finish_has_no_stray_whitespace_or_trailing_connector():
    for idx, finish in FILAMENT_FINISH.items():
        assert finish == finish.strip(), idx
        if finish:
            assert finish.split()[-1].lower() not in {"for", "and", "with"}, (idx, finish)
            # "for AMS" is the one finish that reads right starting with a connector.
            if finish.split()[0].lower() in {"for", "and", "with"}:
                assert idx == "GFU02", (idx, finish)


# One literal label per ID with a finish, written by hand (family as a printer reports it
# or, for the unproven ones, a plausible type). Black hex has no catalogue row.
_EXPECTED = [
    ("PLA", "GFA00", "PLA Basic"), ("PLA", "GFA01", "PLA Matte"), ("PLA", "GFA02", "PLA Metal"),
    ("PLA", "GFA05", "PLA Silk"), ("PLA", "GFA06", "PLA Silk+"), ("PLA", "GFA07", "PLA Marble"),
    ("PLA", "GFA08", "PLA Sparkle"), ("PLA", "GFA09", "PLA Tough"), ("PLA", "GFA11", "PLA Aero"),
    ("PLA", "GFA12", "PLA Glow"), ("PLA", "GFA13", "PLA Dynamic"), ("PLA", "GFA15", "PLA Galaxy"),
    ("PLA", "GFA16", "PLA Wood"),
    ("PLA", "GFL00", "PLA PolyLite"), ("PLA", "GFL01", "PLA PolyTerra"), ("PLA", "GFL03", "PLA eSUN+"),
    ("PLA", "GFL04", "PLA Overture"), ("PLA", "GFL05", "PLA Overture Matte"),
    ("PLA", "GFL95", "PLA High Speed"), ("PLA", "GFL96", "PLA Generic Silk"),
    ("PLA-CF", "GFL98", "PLA-CF Generic"),
    ("PLA-CF", "GFA50", "PLA-CF"), ("ASA-CF", "GFB51", "ASA-CF"), ("PETG-CF", "GFG50", "PETG-CF"),
    ("PA6-CF", "GFL50", "PA6-CF Fiberon CF"), ("PA6-GF", "GFL51", "PA6-GF Fiberon GF"),
    ("PA-CF", "GFN03", "PA-CF"), ("PA6-CF", "GFN05", "PA6-CF PA6 CF"), ("PA6-GF", "GFN08", "PA6-GF PA6 GF"),
    ("PPA-CF", "GFN06", "PPA-CF"), ("PPA-GF", "GFN96", "PPA-GF"),
    ("PP-GF", "GFP95", "PP-GF"), ("PP-CF", "GFP96", "PP-CF"), ("PE-CF", "GFP98", "PE-CF"),
    ("PPS-CF", "GFT02", "PPS-CF"),
    ("ABS", "GFB99", "ABS Generic"), ("ASA", "GFB98", "ASA Generic"),
    ("ABS", "GFB60", "ABS PolyLite"), ("ASA", "GFB61", "ASA PolyLite"),
    ("ASA-AERO", "GFB02", "ASA-AERO"), ("ABS-GF", "GFB50", "ABS-GF"),
    ("PC", "GFC01", "PC FR"), ("PC", "GFC99", "PC Generic"),
    ("PETG", "GFG00", "PETG Basic"), ("PETG", "GFG01", "PETG Translucent"), ("PETG", "GFG02", "PETG HF"),
    ("PETG", "GFG60", "PETG PolyLite"), ("PETG", "GFG96", "PETG Generic HF"),
    ("PETG-CF", "GFG98", "PETG-CF Generic CF"), ("PCTG", "GFG97", "PCTG Generic"),
    ("PETG", "GFL06", "PETG ESD"), ("PETG", "GFL55", "PETG rCF"),
    ("PET-CF", "GFL54", "PET-CF Fiberon"), ("PA612-CF", "GFL53", "PA612-CF"),
    ("PA12-CF", "GFL52", "PA-CF PA12"), ("PAHT-CF", "GFN04", "PA-CF PAHT"), ("PA-CF", "GFN98", "PA-CF Generic"),
    ("PPA-CF", "GFN97", "PPA-CF Generic"), ("PPS-CF", "GFT98", "PPS-CF Generic"), ("PVA", "GFS99", "PVA Generic"),
    ("PLA", "GFS00", "PLA Support W"), ("PLA", "GFS01", "PLA Support G"),
    ("PLA", "GFS02", "PLA Support for PLA"), ("PA", "GFS03", "PA Support for PA/PET"),
    ("PLA", "GFS05", "PLA Support for PLA/PETG"), ("ABS", "GFS06", "ABS Support for ABS"),
    ("TPU", "GFU00", "TPU 95A HF"), ("TPU", "GFU01", "TPU 95A"), ("TPU", "GFU02", "TPU for AMS"),
    ("TPU", "GFU98", "TPU Generic for AMS"),
]  # fmt: skip


@pytest.mark.parametrize(("family", "idx", "expected"), _EXPECTED)
def test_expected_label_for_every_ID_with_a_finish(family, idx, expected):
    assert resolve_label(family, idx, "#000000", _LOOKUPS) == f"{expected} #000000"


def test_expected_table_covers_every_nonempty_finish():
    covered = {idx for _, idx, _ in _EXPECTED}
    assert {i for i, f in FILAMENT_FINISH.items() if f} <= covered


def test_bambu_rows_win_over_other_manufacturers_for_the_same_material_and_hex():
    real = next(c for c in DEFAULT_COLOR_CATALOG if c[0] == "Bambu Lab" and c[3] == "PLA Matte")
    _, bambu_name, hex_color, material = real
    key = hex_color.lstrip("#").lower()
    rival = ColorCandidate("Rival Name", "Other Brand", material, True)
    bambu = ColorCandidate(bambu_name, "Bambu Lab", material, False)
    for order in ([rival, bambu], [bambu, rival]):
        lookups = LabelLookups(colors={key: order})
        assert resolve_label("PLA", "GFA01", hex_color, lookups) == f"PLA Matte {bambu_name}"
    # Third-party IDs have no Bambu rows to prefer: any manufacturer's exact row is used.
    lookups = LabelLookups(colors={key: [ColorCandidate("Rival Name", "Other Brand", "PLA PolyLite", True)]})
    assert resolve_label("PLA", "GFL00", hex_color, lookups) == "PLA PolyLite Rival Name"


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


# Real Bambu Lab catalogue colours for the filled variants: the finish "CF" is part of the
# family "PLA-CF", so it must not stand between the family and the catalogue row.
@pytest.mark.parametrize(
    ("family", "idx", "hex_color", "expected"),
    [
        ("PLA-CF", "GFA50", "#951E23", "PLA-CF Burgundy Red"),
        ("PLA-CF", "GFA50", "951E23FF", "PLA-CF Burgundy Red"),
        ("PETG-CF", "GFG50", "#16B08E", "PETG-CF Malachite Green"),
        ("PETG-CF", "GFG50", "16B08EFF", "PETG-CF Malachite Green"),
        ("PETG-CF", "GFG50", "#000000", "PETG-CF Black"),
        # The family the printer reports leads: "PLA" + "CF" keeps the finish and finds no row.
        ("PLA", "GFA50", "#951E23", "PLA CF #951E23"),
        # No catalogue rows for ASA-CF, so the hex shows.
        ("ASA-CF", "GFB51", "#000000", "ASA-CF #000000"),
        # The catalogue calls this material PAHT-CF, which the canonical family PA-CF plus
        # the finish PAHT cannot reach, so the hex shows.
        ("PAHT-CF", "GFN04", "#1A1A1A", "PA-CF PAHT #1A1A1A"),
    ],
)
def test_real_bambu_colours_for_filled_variants(family, idx, hex_color, expected):
    from collections import defaultdict

    colors: dict[str, list[ColorCandidate]] = defaultdict(list)
    for manufacturer, name, hex_value, material in DEFAULT_COLOR_CATALOG:
        colors[hex_value.lstrip("#").lower()].append(ColorCandidate(name, manufacturer, material, True))
    assert resolve_label(family, idx, hex_color, LabelLookups(colors=colors)) == expected
