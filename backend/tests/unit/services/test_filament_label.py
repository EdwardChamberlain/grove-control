"""Filament label resolver: one name for a printer tray and a 3MF slot, from the shipped data files."""

import pytest

from backend.app.services.filament_label import (
    add_labels_to_requirements,
    colour_name_reason,
    label_fields,
    normalize_hex,
    resolve_color,
    resolve_colour_name,
    resolve_label,
    series_name,
)
from backend.app.utils import filament_data
from backend.app.utils.preset_names import BUILTIN_FILAMENT_NAMES


@pytest.mark.parametrize(
    ("family", "idx", "color", "expected"),
    [
        # Same filament from a tray (RRGGBBAA) and a 3MF slot (#RRGGBB) reads the same.
        ("PLA", "GFA01", "FFFFFFFF", "Bambu PLA Matte Ivory White"),
        ("PLA", "GFA01", "#FFFFFF", "Bambu PLA Matte Ivory White"),
        ("PLA", "GFA00", "FFFFFFFF", "Bambu PLA Basic Jade White"),
        ("PLA", "GFA05", "#FFFFFF", "Bambu PLA Silk White"),
        # The series name comes from the ID alone, whatever material the printer reports.
        (" pla ", "GFA05", "#FFFFFF", "Bambu PLA Silk White"),
        ("PETG", "GFA05", "#FFFFFF", "Bambu PLA Silk White"),
        ("", "GFA05", "#FFFFFF", "Bambu PLA Silk White"),
        # Unknown or custom ID: the material and the raw ID, then the hex. Never a name.
        ("PLA", "P1234", "#FFFFFF", "PLA P1234 #FFFFFF"),
        ("PLA", "GFA99", "#FFFFFF", "PLA GFA99 #FFFFFF"),
        (" pla ", "P1234", "#FFFFFF", "PLA P1234 #FFFFFF"),
        ("", "P1234", "#FFFFFF", "P1234 #FFFFFF"),
        # Empty ID: the material alone, plus the colour as a hex (no series to look a name up by).
        ("PLA", "", "#FFFFFF", "PLA #FFFFFF"),
        ("PLA", None, "#FFFFFF", "PLA #FFFFFF"),
        ("PLA", "  ", "#FFFFFF", "PLA #FFFFFF"),
        ("PLA", "", "", "PLA"),
        # Generic series name no colours: the series name and the hex.
        ("PETG", "GFG99", "#FFFFFF", "Generic PETG #FFFFFF"),
        ("PLA", "GFL99", "#000000", "Generic PLA #000000"),
        ("PLA", "GFL99", "000000FF", "Generic PLA #000000"),
        # A known series with no row at that hex: the hex.
        ("PLA", "GFA11", "#123456", "Bambu PLA Aero #123456"),
        ("PLA", "GFA11", "#000000", "Bambu PLA Aero Black"),
        # Third-party series keep their own rows (ported into the corrections file).
        ("PLA", "GFL05", "#E1E4DD", "Overture Matte PLA White"),
        ("PLA", "GFL03", "#373838", "eSUN PLA+ Black"),
        # Alpha 00 with no row of its own is clear, whatever the RGB, for known, unknown and empty IDs.
        ("PETG", "GFG00", "FFFFFF00", "Bambu PETG Basic Clear"),
        ("PETG", "GFG00", "00000000", "Bambu PETG Basic Clear"),
        ("PLA", "GFL99", "00000000", "Generic PLA Clear"),
        ("PLA", "P1234", "00000000", "PLA P1234 Clear"),
        ("PLA", "", "00000000", "PLA Clear"),
        # Silk Gold is E5B03D; the Silk+ gold (F4A925) is a different series' colour.
        ("PLA", "GFA05", "#E5B03D", "Bambu PLA Silk Gold"),
        ("PLA", "GFA05", "E5B03DFF", "Bambu PLA Silk Gold"),
        ("PLA", "GFA05", "#F4A925", "Bambu PLA Silk #F4A925"),
        ("PLA", "GFA06", "#F4A925", "Bambu PLA Silk+ Gold"),
        # Hex must be exactly 6 digits (or 8 with alpha); anything else is no colour.
        ("PLA", "GFA01", "#GGGGGG", "Bambu PLA Matte"),
        ("PLA", "GFA01", "FFFFFF0", "Bambu PLA Matte"),
        ("PLA", "GFA01", "zzzzzz", "Bambu PLA Matte"),
        ("PLA", "GFA01", "", "Bambu PLA Matte"),
        # Nothing loaded.
        ("", "", "00000000", ""),
        (None, None, None, ""),
    ],
)
def test_resolve_label(family, idx, color, expected):
    assert resolve_label(family, idx, color) == expected


def test_normalize_hex():
    assert normalize_hex("#AbCdEf") == ("abcdef", None)
    assert normalize_hex("abcdef80") == ("abcdef", "80")
    assert normalize_hex("nope") == ("", None)
    assert normalize_hex(None) == ("", None)


def test_series_name_for_known_unknown_and_empty_ids():
    assert series_name("PLA", "GFA01") == "Bambu PLA Matte"
    assert series_name("PA12-CF", "XYZ") == "PA-CF XYZ"  # material is the canonical family
    assert series_name("pla ", "") == "PLA"
    assert series_name("", "") == ""


def test_the_family_the_printer_reports_never_changes_a_known_series():
    for idx, name in BUILTIN_FILAMENT_NAMES.items():
        for family in ("PLA", "PLA-CF", "PA-CF", "PAHT-CF", "TPU", ""):
            assert series_name(family, idx) == name


def test_the_same_hex_is_named_by_the_series_it_is_in():
    assert resolve_label("PLA", "GFA00", "FFFFFFFF") == "Bambu PLA Basic Jade White"
    assert resolve_label("PLA", "GFA01", "FFFFFFFF") == "Bambu PLA Matte Ivory White"
    assert resolve_label("PLA", "GFA05", "FFFFFFFF") == "Bambu PLA Silk White"
    assert resolve_label("PLA", "GFL05", "FFFFFFFF") != resolve_label("PLA", "GFL04", "FFFFFFFF")


def test_a_tray_and_a_slot_of_the_same_filament_read_the_same_whatever_the_alpha():
    # PETG Translucent rows carry odd alphas; the tray's 8 digits and the 3MF's 6 name it alike.
    rows = [r for r in filament_data.table().colours["GFG01"] if r["type"] == "single"]
    assert rows
    for row in rows:
        rgba = row["rgba"][0]
        assert resolve_label("PETG", "GFG01", rgba) == f"Bambu PETG Translucent {row['name']}"
        if rgba.endswith("00"):
            continue  # a clear-only colour names only itself, not the 6-digit or opaque reading
        assert resolve_label("PETG", "GFG01", rgba) == resolve_label("PETG", "GFG01", f"#{rgba[:6]}")
    assert resolve_label("PETG", "GFG01", "8E8E8E80") == resolve_label("PETG", "GFG01", "#8E8E8E")
    assert resolve_label("PETG", "GFG01", "8E8E8E80").endswith("Translucent Gray")


def test_a_label_needs_no_database():
    # resolve_label and add_labels_to_requirements are plain functions of their arguments.
    reqs = [{"slot_id": 1, "type": "PLA", "color": "#FFFFFF", "tray_info_idx": "GFA00"}]
    assert add_labels_to_requirements(reqs) is None
    assert reqs[0]["label"] == "Bambu PLA Basic Jade White"
    assert resolve_color("#00000000", "GFS05") == "Nature"


def test_builtin_series_names_are_unique_and_clean():
    names = list(BUILTIN_FILAMENT_NAMES.values())
    seen: dict[str, str] = {}
    for idx, name in BUILTIN_FILAMENT_NAMES.items():
        assert name == " ".join(name.split()), idx  # no stray or doubled whitespace
        assert len(name.split()) >= 2, idx  # "{brand} {product}"
        key = name.lower()
        assert key not in seen, f"{idx} and {seen[key]} are both called {name!r}"
        seen[key] = idx
    assert len(seen) == len(names)


def _possible_labels(idx: str) -> set[str]:
    """Every label a built-in ID can render: with each colour name of the series, with a hex and bare."""
    name = BUILTIN_FILAMENT_NAMES[idx]
    colours = {"#000000", "#FFFFFF", "Clear", ""}
    colours |= {row["name"] for row in filament_data.table().colours.get(idx, [])}
    return {f"{name} {colour}".strip() for colour in colours}


def test_two_different_ids_never_render_the_same_label():
    seen: dict[str, str] = {}
    for idx in BUILTIN_FILAMENT_NAMES:
        for label in _possible_labels(idx):
            assert label.lower() not in seen or seen[label.lower()] == idx, (
                f"{idx} and {seen[label.lower()]} both render {label!r}"
            )
            seen[label.lower()] = idx
    # Custom IDs read as the material and their own ID, so they cannot meet a built-in name either.
    assert resolve_label("PLA", "GFA01X", "#000000") != resolve_label("PLA", "GFA01", "#000000")


# Real Bambu Lab colours of the filled variants, named from the Bambu colour file.
@pytest.mark.parametrize(
    ("family", "idx", "hex_color", "expected"),
    [
        ("PLA-CF", "GFA50", "#000000", "Bambu PLA-CF Black"),
        ("PLA-CF", "GFA50", "000000FF", "Bambu PLA-CF Black"),
        ("PETG-CF", "GFG50", "#000000", "Bambu PETG-CF Black"),
        # Whatever family is reported, the ID decides: "PLA" does not hide the CF row.
        ("PLA", "GFA50", "#000000", "Bambu PLA-CF Black"),
        # The family collapses to PA-CF but the series does not.
        ("PAHT-CF", "GFN04", "#000000", "Bambu PAHT-CF Black"),
        ("PA-CF", "GFN04", "000000FF", "Bambu PAHT-CF Black"),
        ("PA-CF", "GFN04", "#1A1A1A", "Bambu PAHT-CF #1A1A1A"),
        ("ASA-CF", "GFB51", "#000000", "Bambu ASA-CF Black"),
        # A series with no rows in the file: no name at this hex for it.
        ("PA-CF", "GFN03", "#1A1A1A", "Bambu PA-CF #1A1A1A"),
    ],
)
def test_real_bambu_colours_for_filled_variants(family, idx, hex_color, expected):
    assert resolve_label(family, idx, hex_color) == expected


def test_a_clear_only_row_names_only_the_clear_colour():
    # GFG01 has "Clear" at 00000000 and no other row for 000000: opaque black is not "Clear".
    assert resolve_label("PETG", "GFG01", "00000000") == "Bambu PETG Translucent Clear"
    assert resolve_label("PETG", "GFG01", "000000FF") == "Bambu PETG Translucent #000000"
    assert resolve_label("PETG", "GFG01", "#000000") == "Bambu PETG Translucent #000000"
    assert resolve_label("PETG", "GFG01", "00000080") == "Bambu PETG Translucent #000000"


def test_the_decided_collision_behaviour_is_unchanged():
    # GFS05 and GFC00 each have an opaque and an alpha-00 row for 000000; alpha chooses, 6 digits stay a hex.
    assert resolve_label("PLA", "GFS05", "00000000") == "Bambu Support For PLA/PETG Nature"
    assert resolve_label("PLA", "GFS05", "000000FF") == "Bambu Support For PLA/PETG Black"
    assert resolve_label("PLA", "GFS05", "#000000") == "Bambu Support For PLA/PETG #000000"
    assert resolve_label("PLA", "GFC00", "00000000") == "Bambu PC Transparent"
    assert resolve_label("PLA", "GFC00", "000000FF") == "Bambu PC Black"
    assert resolve_label("PLA", "GFC00", "#000000") == "Bambu PC #000000"


@pytest.mark.parametrize(
    ("idx", "color", "name", "reason"),
    [
        ("GFA01", "FFFFFFFF", "Ivory White", None),
        ("GFA00", "FFFFFFFF", "Jade White", None),
        ("GFA01", "FFFFFF00", "Clear", None),
        ("GFA00", "123456FF", None, "not_listed"),
        ("GFL99", "123456FF", None, "generic"),
        ("GFX99", "123456FF", None, "unknown_series"),
        ("", "123456FF", None, "unknown_series"),
        ("GFA01", "", None, None),
        ("GFX99", "", None, "unknown_series"),
        ("GFX99", None, None, "unknown_series"),
        ("", "", None, None),
        ("GFL99", "", None, None),
    ],
)
def test_colour_name_and_reason(idx, color, name, reason):
    assert resolve_colour_name(color, idx) == name
    assert colour_name_reason(color, idx) == reason


@pytest.mark.parametrize(
    ("family", "idx", "color", "series", "colour_name", "reason"),
    [
        # The same white is named by its series: Matte and Basic differ.
        ("PLA", "GFA01", "#FFFFFF", "Bambu PLA Matte", "Ivory White", None),
        ("PLA", "GFA00", "FFFFFFFF", "Bambu PLA Basic", "Jade White", None),
        # A generic series has no colour rows: no name, and the reason says why (the label shows the hex).
        ("PETG", "GFG99", "#FFFFFF", "Generic PETG", None, "generic"),
        # An unknown ID reads as material and ID, with no name.
        ("PLA", "P1234", "#FFFFFF", "PLA P1234", None, "unknown_series"),
        # A known series that does not list the colour.
        ("PLA", "GFA00", "#123456", "Bambu PLA Basic", None, "not_listed"),
        # Clear is its own colour.
        ("PETG", "GFG00", "FFFFFF00", "Bambu PETG Basic", "Clear", None),
        # Nothing loaded: no series and no colour name. No colour: a series and no name, and no reason.
        ("", "", "", "", None, None),
        ("", "", "FFFFFFFF", "", None, None),
        ("PLA", "GFA01", "", "Bambu PLA Matte", None, None),
        # An unlisted ID is reported as unknown even with no colour (job slots, matches and available filaments).
        ("PLA", "P1234", "", "PLA P1234", None, "unknown_series"),
    ],
)
def test_label_fields_split_the_label_into_series_and_colour_name(family, idx, color, series, colour_name, reason):
    assert label_fields(family, idx, color) == {
        "label": resolve_label(family, idx, color),
        "series": series,
        "colour_name": colour_name,
        "colour_name_reason": reason,
    }


def test_requirements_carry_label_series_and_colour_name():
    filaments = [
        {"slot_id": 1, "type": "PLA", "color": "#FFFFFF", "tray_info_idx": "GFA01"},
        {"slot_id": 2, "type": "PLA", "color": "#FFFFFF", "tray_info_idx": "GFA00"},
        {"slot_id": 3, "type": "PETG", "color": "#123456"},
        {"slot_id": 4, "type": "PLA", "color": "", "tray_info_idx": "P1234"},
    ]
    add_labels_to_requirements(filaments)
    assert [(f["series"], f["colour_name"], f["colour_name_reason"]) for f in filaments] == [
        ("Bambu PLA Matte", "Ivory White", None),
        ("Bambu PLA Basic", "Jade White", None),
        ("PETG", None, "unknown_series"),
        ("PLA P1234", None, "unknown_series"),
    ]
    assert [f["label"] for f in filaments] == [
        "Bambu PLA Matte Ivory White",
        "Bambu PLA Basic Jade White",
        "PETG #123456",
        "PLA P1234",
    ]
