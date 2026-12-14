"""Filament label resolver: one name for a printer tray and a 3MF slot."""

from collections import defaultdict

import pytest

from backend.app.core.catalog_defaults import DEFAULT_COLOR_CATALOG
from backend.app.models.color_catalog import ColorCatalogEntry
from backend.app.services.filament_label import (
    ColorCandidate,
    LabelLookups,
    add_labels_to_requirements,
    load_label_lookups,
    resolve_label,
    series_color_name,
    series_name,
)
from backend.app.utils.preset_names import BUILTIN_FILAMENT_NAMES

_COLORS = {
    "ffffff": [
        ColorCandidate("Jade White", "Bambu Lab", "PLA Basic", True),
        ColorCandidate("Ivory White", "Bambu Lab", "PLA Matte", True),
        ColorCandidate("White", "Bambu Lab", "PLA Silk", True),
        ColorCandidate("Overture White", "Overture", "PLA Matte", True),
    ],
    "f4a925": [ColorCandidate("Gold", "Bambu Lab", "PLA Silk", True)],
}
_LOOKUPS = LabelLookups(colors=_COLORS)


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
        # Unknown or custom ID: the material and the raw ID. Never a catalogue name.
        ("PLA", "P1234", "#FFFFFF", "PLA P1234 #FFFFFF"),
        ("PLA", "GFA99", "#FFFFFF", "PLA GFA99 #FFFFFF"),
        (" pla ", "P1234", "#FFFFFF", "PLA P1234 #FFFFFF"),
        ("", "P1234", "#FFFFFF", "P1234 #FFFFFF"),
        # Empty ID: the material alone, plus the colour as a hex (no series to look a name up by).
        ("PLA", "", "#FFFFFF", "PLA #FFFFFF"),
        ("PLA", None, "#FFFFFF", "PLA #FFFFFF"),
        ("PLA", "  ", "#FFFFFF", "PLA #FFFFFF"),
        ("PLA", "", "", "PLA"),
        # Known series with no catalogue row at that hex or none for the product: the hex.
        ("PETG", "GFG99", "#FFFFFF", "Generic PETG #FFFFFF"),
        ("PLA", "GFA11", "#000000", "Bambu PLA Aero #000000"),
        ("PLA", "GFL05", "#FFFFFF", "Overture Matte PLA #FFFFFF"),
        # Alpha 00 is clear, whatever the RGB, for known, unknown and empty IDs.
        ("PETG", "GFG00", "FFFFFF00", "Bambu PETG Basic Clear"),
        ("PETG", "GFG00", "00000000", "Bambu PETG Basic Clear"),
        ("PLA", "P1234", "00000000", "PLA P1234 Clear"),
        ("PLA", "", "00000000", "PLA Clear"),
        # No catalogue entry: the hex. 3MF Bambu Gold differs from the catalogue's.
        ("PLA", "GFA05", "#E5B03D", "Bambu PLA Silk #E5B03D"),
        ("PLA", "GFA05", "E5B03DFF", "Bambu PLA Silk #E5B03D"),
        ("PLA", "GFA05", "#F4A925", "Bambu PLA Silk Gold"),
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
    assert resolve_label(family, idx, color, _LOOKUPS) == expected


def test_series_name_for_known_unknown_and_empty_ids():
    assert series_name("PLA", "GFA01") == "Bambu PLA Matte"
    assert series_name("PA12-CF", "XYZ") == "PA-CF XYZ"  # material is the canonical family
    assert series_name("pla ", "") == "PLA"
    assert series_name("", "") == ""


def test_the_family_the_printer_reports_never_changes_a_known_series():
    # This is what made repeated-word rules ("CF" in "PLA-CF") necessary before: now the ID
    # is the whole name, so a family that disagrees with it changes nothing.
    for idx, name in BUILTIN_FILAMENT_NAMES.items():
        for family in ("PLA", "PLA-CF", "PA-CF", "PAHT-CF", "TPU", ""):
            assert series_name(family, idx) == name


def test_the_catalogue_only_names_a_colour_for_the_series_own_brand_and_product():
    rows = _COLORS["ffffff"]
    assert series_color_name(rows, "Bambu PLA Matte") == "Ivory White"
    assert series_color_name(rows, "Overture PLA Matte") == "Overture White"
    # Same product word, other brand: the Bambu and Overture rows never lend each other a name.
    assert series_color_name(rows, "eSUN PLA Matte") is None
    assert series_color_name(rows, "Generic PLA Matte") is None
    # No product after the brand, or no row for it.
    assert series_color_name(rows, "Bambu") is None
    assert series_color_name(rows, "Bambu PLA Aero") is None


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
    """Every label a built-in ID can render: with each catalogue colour name, with a hex and bare."""
    name = BUILTIN_FILAMENT_NAMES[idx]
    colours = {"#000000", "#FFFFFF", "Clear", ""}
    for manufacturer, colour, _hex, material in DEFAULT_COLOR_CATALOG:
        if series_color_name([ColorCandidate(colour, manufacturer, material, True)], name):
            colours.add(colour)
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
    assert resolve_label("PLA", "GFA01X", "#000000", _LOOKUPS) != resolve_label("PLA", "GFA01", "#000000", _LOOKUPS)


def test_the_catalogue_resolves_to_a_label_for_every_series_it_names():
    # The Bambu Lab catalogue products that have a series: each product word is reachable.
    products = {material for manufacturer, _n, _h, material in DEFAULT_COLOR_CATALOG if manufacturer == "Bambu Lab"}
    reachable = {name.partition(" ")[2] for name in BUILTIN_FILAMENT_NAMES.values() if name.startswith("Bambu ")}
    assert {"PLA Basic", "PLA Matte", "PLA Silk", "PLA-CF", "PETG-CF", "PETG HF", "TPU 95A", "PAHT-CF"} <= (
        products & reachable
    )


def test_bambu_rows_only_name_bambu_series_even_when_another_brand_has_the_same_product():
    real = next(c for c in DEFAULT_COLOR_CATALOG if c[0] == "Bambu Lab" and c[3] == "PLA Matte")
    _, bambu_name, hex_color, material = real
    key = hex_color.lstrip("#").lower()
    rival = ColorCandidate("Rival Name", "Other Brand", material, True)
    bambu = ColorCandidate(bambu_name, "Bambu Lab", material, False)
    for order in ([rival, bambu], [bambu, rival]):
        lookups = LabelLookups(colors={key: order})
        assert resolve_label("PLA", "GFA01", hex_color, lookups) == f"Bambu PLA Matte {bambu_name}"
    # A series of another brand takes that brand's own rows, not Bambu's.
    lookups = LabelLookups(colors={key: [bambu, ColorCandidate("Over Name", "Overture", "PLA Matte", True)]})
    assert resolve_label("PLA", "GFL05", hex_color, lookups) == f"Overture Matte PLA #{key.upper()}"
    lookups = LabelLookups(colors={key: [ColorCandidate("Over Name", "Overture", "PLA", True)]})
    assert resolve_label("PLA", "GFL04", hex_color, lookups) == "Overture PLA Over Name"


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
    assert tray == slot == "Bambu PLA Matte Ivory White"

    reqs = [{"slot_id": 1, "type": "PLA", "color": "#FFFFFF", "tray_info_idx": "GFA00"}]
    await add_labels_to_requirements(db_session, reqs)
    assert reqs[0]["label"] == "Bambu PLA Basic Jade White"


# Real Bambu Lab catalogue colours, including the filled variants whose product word is the
# whole material ("PLA-CF"): the series name is the label, so no repeated-word rule is needed.
@pytest.mark.parametrize(
    ("family", "idx", "hex_color", "expected"),
    [
        ("PLA-CF", "GFA50", "#951E23", "Bambu PLA-CF Burgundy Red"),
        ("PLA-CF", "GFA50", "951E23FF", "Bambu PLA-CF Burgundy Red"),
        ("PETG-CF", "GFG50", "#16B08E", "Bambu PETG-CF Malachite Green"),
        ("PETG-CF", "GFG50", "16B08EFF", "Bambu PETG-CF Malachite Green"),
        ("PETG-CF", "GFG50", "#000000", "Bambu PETG-CF Black"),
        # Whatever family is reported, the ID decides: "PLA" no longer hides the CF row.
        ("PLA", "GFA50", "#951E23", "Bambu PLA-CF Burgundy Red"),
        # The known PAHT-CF gap is closed: the family collapses to PA-CF but the series does not.
        ("PAHT-CF", "GFN04", "#1A1A1A", "Bambu PAHT-CF Black"),
        ("PA-CF", "GFN04", "1A1A1AFF", "Bambu PAHT-CF Black"),
        # No catalogue rows for ASA-CF, so the hex shows.
        ("ASA-CF", "GFB51", "#000000", "Bambu ASA-CF #000000"),
        # A different product: no rows at this hex for it.
        ("PA-CF", "GFN03", "#1A1A1A", "Bambu PA-CF #1A1A1A"),
    ],
)
def test_real_bambu_colours_for_filled_variants(family, idx, hex_color, expected):
    colors: dict[str, list[ColorCandidate]] = defaultdict(list)
    for manufacturer, name, hex_value, material in DEFAULT_COLOR_CATALOG:
        colors[hex_value.lstrip("#").lower()].append(ColorCandidate(name, manufacturer, material, True))
    assert resolve_label(family, idx, hex_color, LabelLookups(colors=colors)) == expected
