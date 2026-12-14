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
from backend.app.utils import bambu_filament_data
from backend.app.utils.preset_names import ANY_MANUFACTURER, BUILTIN_FILAMENT_NAMES, FILAMENT_COLOUR_ROWS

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
        ("PLA", "GFA11", "#123456", "Bambu PLA Aero #123456"),
        ("PLA", "GFA11", "#000000", "Bambu PLA Aero Black"),
        ("PLA", "GFL05", "#FFFFFF", "Overture Matte PLA Overture White"),
        # Alpha 00 is clear, whatever the RGB, for known, unknown and empty IDs.
        ("PETG", "GFG00", "FFFFFF00", "Bambu PETG Basic Clear"),
        ("PETG", "GFG00", "00000000", "Bambu PETG Basic Clear"),
        ("PLA", "P1234", "00000000", "PLA P1234 Clear"),
        ("PLA", "", "00000000", "PLA Clear"),
        # Bambu series are named from the Bambu colour file by exact RGBA: Silk Gold is E5B03D, and
        # the Silk+ gold (F4A925) is a different series' colour, so it is only a hex here.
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


def test_the_catalogue_only_names_a_colour_from_the_series_own_rows():
    rows = _COLORS["ffffff"]
    assert series_color_name(rows, ("Bambu Lab", "PLA Matte")) == "Ivory White"
    assert series_color_name(rows, ("Bambu Lab", "PLA Basic")) == "Jade White"
    assert series_color_name(rows, ("Overture", "PLA Matte")) == "Overture White"
    # Same product, other manufacturer, or a product with no row: no name.
    assert series_color_name(rows, ("eSUN", "PLA Matte")) is None
    assert series_color_name(rows, ("Bambu Lab", "PLA Aero")) is None
    assert series_color_name(rows, None) is None
    # Any manufacturer's rows for a material, Bambu Lab first.
    assert series_color_name(rows, (ANY_MANUFACTURER, "PLA Matte")) == "Ivory White"


def test_the_chosen_name_does_not_depend_on_row_order():
    rows = [
        ColorCandidate("White", "Hatchbox", "PLA", True),
        ColorCandidate("Pristine White", "Prusament", "PLA", True),
        ColorCandidate("Custom White", "Zed", "PLA", False),
    ]
    for order in (rows, rows[::-1], [rows[1], rows[2], rows[0]]):
        # Same priority: the manufacturer, then the name, decide.
        assert series_color_name(order, (ANY_MANUFACTURER, "PLA")) == "White"
    bambu = ColorCandidate("Bambu White", "Bambu Lab", "PLA", False)
    for order in ([*rows, bambu], [bambu, *rows[::-1]]):
        assert series_color_name(order, (ANY_MANUFACTURER, "PLA")) == "Bambu White"


def test_a_default_row_beats_a_custom_row_of_the_same_manufacturer_and_material():
    custom = ColorCandidate("A Custom Name", "Bambu Lab", "PLA Matte", False)
    default = ColorCandidate("Ivory White", "Bambu Lab", "PLA Matte", True)
    for order in ([custom, default], [default, custom]):
        assert series_color_name(order, ("Bambu Lab", "PLA Matte")) == "Ivory White"
    # Without a default the custom row still names the colour.
    assert series_color_name([custom], ("Bambu Lab", "PLA Matte")) == "A Custom Name"


_EXPECTED_KEYS = {
    "GFG99": (ANY_MANUFACTURER, "PETG"),
    "GFL01": ("Polymaker", "PolyTerra PLA"),
    "GFL03": ("eSUN", "PLA+"),
    "GFL04": ("Overture", "PLA"),
    "GFL05": ("Overture", "PLA Matte"),
    "GFL99": (ANY_MANUFACTURER, "PLA"),
}


def test_the_colour_key_of_every_series_is_pinned():
    assert {i: k for i, k in FILAMENT_COLOUR_ROWS.items() if k} == _EXPECTED_KEYS
    assert all(k is None for i, k in FILAMENT_COLOUR_ROWS.items() if i not in _EXPECTED_KEYS)


def test_the_same_hex_is_named_by_the_series_it_is_in():
    colors: dict[str, list[ColorCandidate]] = defaultdict(list)
    for manufacturer, name, hex_value, material in DEFAULT_COLOR_CATALOG:
        colors[hex_value.lstrip("#").lower()].append(ColorCandidate(name, manufacturer, material, True))
    lookups = LabelLookups(colors=colors)

    assert resolve_label("PLA", "GFA00", "FFFFFFFF", lookups) == "Bambu PLA Basic Jade White"
    assert resolve_label("PLA", "GFA01", "FFFFFFFF", lookups) == "Bambu PLA Matte Ivory White"
    assert resolve_label("PLA", "GFA05", "FFFFFFFF", lookups) == "Bambu PLA Silk White"


def _resolving(rows_key):
    manufacturer, material = rows_key
    return [
        (m, n, h, mat)
        for m, n, h, mat in DEFAULT_COLOR_CATALOG
        if mat == material and (manufacturer == ANY_MANUFACTURER or m == manufacturer)
    ]


def test_every_series_has_an_explicit_colour_key():
    assert set(FILAMENT_COLOUR_ROWS) == set(BUILTIN_FILAMENT_NAMES)


@pytest.mark.parametrize(("idx", "rows_key"), [(i, k) for i, k in FILAMENT_COLOUR_ROWS.items() if k])
def test_every_colour_key_resolves_to_catalogue_rows(idx, rows_key):
    assert _resolving(rows_key), f"{idx} points at {rows_key}, which matches no default catalogue row"


# Catalogue groups no series claims, each on purpose: the table has no series for the product.
_NO_SERIES = {
    ("3DXTECH", "ASA"),
    ("3DXTECH", "Carbon Fiber PLA"),
    ("3DXTECH", "ECOMAX PLA"),
    ("3DXTECH", "rPETG"),
    ("ColorFabb", "PLA/PHA"),
    ("ColorFabb", "XT"),
    ("Creality", "Hyper PLA"),
    ("Creality", "Hyper PLA-CF"),
    ("Creality", "Silk PLA"),
    ("Elegoo", "PLA+"),
    ("Elegoo", "Silk PLA"),
    ("Eryone", "ASA"),
    ("Eryone", "PLA Wood"),
    ("Eryone", "PLA+"),
    ("Fiberlogy", "ASA"),
    ("Fiberlogy", "Easy PETG"),
    ("Fiberlogy", "Easy PLA"),
    ("Fiberlogy", "FiberSilk Metallic"),
    ("Fiberlogy", "Impact PLA"),
    ("Fillamentum", "ASA Extrafill"),
    ("Fillamentum", "CPE HG100"),
    ("Fillamentum", "Flexfill TPU 98A"),
    ("Fillamentum", "PLA Extrafill"),
    ("FormFutura", "EasyFil PLA"),
    ("FormFutura", "ReForm rPLA"),
    ("Inland", "ABS"),
    ("Inland", "PLA+"),
    ("Inland", "Tough PLA"),
    ("Jayo", "PLA+"),
    ("MatterHackers", "Build PLA"),
    ("MatterHackers", "NylonG"),
    ("MatterHackers", "NylonX"),
    ("MatterHackers", "Pro PLA"),
    ("Overture", "ABS"),
    ("Overture", "Glow PLA"),
    ("Overture", "PLA Pro"),
    ("Overture", "Silk PLA"),
    ("Protopasta", "Carbon Fiber PLA"),
    ("Protopasta", "HTPLA"),
    ("Sunlu", "ABS"),
    ("Sunlu", "PLA Meta"),
    ("Sunlu", "PLA Silk"),
    ("Sunlu", "PLA+"),
    ("eSUN", "ABS"),
    ("eSUN", "ABS+"),
    ("eSUN", "PETG-HS"),
    ("eSUN", "PLA Metal"),
    ("eSUN", "PLA Silk"),
    ("eSUN", "PLA-ST"),
    ("eSUN", "Pro PLA+"),
}
# Bambu Lab catalogue groups that no FILAMENT_COLOUR_ROWS key claims, on purpose: their series is named
# from the shipped Bambu colour file (data/bambu_filaments.json) by exact RGBA, never from the catalogue.
# Group material -> the series ID the file names it under. The catalogue says "PLA Support"/"PVA Support";
# the file's series are "Bambu Support For PLA" and "Bambu PVA".
_NAMED_FROM_FILE = {
    "ABS": "GFB00",
    "ASA": "GFB01",
    "PAHT-CF": "GFN04",
    "PETG HF": "GFG02",
    "PETG Translucent": "GFG01",
    "PETG-CF": "GFG50",
    "PLA Basic": "GFA00",
    "PLA Galaxy": "GFA15",
    "PLA Glow": "GFA12",
    "PLA Marble": "GFA07",
    "PLA Matte": "GFA01",
    "PLA Metal": "GFA02",
    "PLA Silk": "GFA05",
    "PLA Sparkle": "GFA08",
    "PLA Support": "GFS02",
    "PLA Tough": "GFA09",
    "PLA Translucent": "GFA17",
    "PLA Wood": "GFA16",
    "PLA-CF": "GFA50",
    "PVA Support": "GFS04",
    "TPU 90A": "GFU03",
    "TPU 95A": "GFU01",
}
_FROM_FILE = {("Bambu Lab", material) for material in _NAMED_FROM_FILE}


def _claimed_groups() -> set[tuple[str, str]]:
    groups = {(m, mat) for m, _n, _h, mat in DEFAULT_COLOR_CATALOG}
    claimed: set[tuple[str, str]] = set()
    for key in FILAMENT_COLOUR_ROWS.values():
        if key:
            claimed |= {g for g in groups if g[1] == key[1] and key[0] in (ANY_MANUFACTURER, g[0])}
    return claimed


def test_every_catalogue_group_is_claimed_or_listed_as_unclaimed():
    groups = {(m, mat) for m, _n, _h, mat in DEFAULT_COLOR_CATALOG}
    claimed = _claimed_groups()
    listed = _NO_SERIES | _FROM_FILE
    assert not groups - claimed - listed, f"catalogue groups with no series: {sorted(groups - claimed - listed)}"
    # A listed group that is claimed, or that is not in the catalogue, is a stale entry.
    assert not listed & claimed, sorted(listed & claimed)
    assert not listed - groups, sorted(listed - groups)
    # Every Bambu Lab group is either named from the file (its series has colour rows there) or has no series.
    assert {g for g in groups if g[0] == "Bambu Lab"} <= _FROM_FILE | _NO_SERIES


@pytest.mark.parametrize(("material", "idx"), sorted(_NAMED_FROM_FILE.items()))
def test_a_bambu_group_named_from_the_file_has_a_series_with_rows_there(material, idx):
    assert bambu_filament_data.has_series(idx)
    assert FILAMENT_COLOUR_ROWS[idx] is None  # the catalogue is not consulted for it
    assert BUILTIN_FILAMENT_NAMES[idx].startswith("Bambu ")


def test_generic_pla_and_petg_keep_naming_colours_from_any_manufacturer():
    assert FILAMENT_COLOUR_ROWS["GFL99"] == (ANY_MANUFACTURER, "PLA")
    assert FILAMENT_COLOUR_ROWS["GFG99"] == (ANY_MANUFACTURER, "PETG")
    colors: dict[str, list[ColorCandidate]] = defaultdict(list)
    for manufacturer, name, hex_value, material in DEFAULT_COLOR_CATALOG:
        colors[hex_value.lstrip("#").lower()].append(ColorCandidate(name, manufacturer, material, True))
    lookups = LabelLookups(colors=colors)
    pla = [(n, h) for m, n, h, mat in DEFAULT_COLOR_CATALOG if mat == "PLA"]
    petg = [(n, h) for m, n, h, mat in DEFAULT_COLOR_CATALOG if mat == "PETG"]
    assert len({h.lower() for _, h in pla}) == 128 and len({h.lower() for _, h in petg}) == 35
    name, hex_color = pla[0]
    label = resolve_label("PLA", "GFL99", hex_color, lookups)
    assert label.startswith("Generic PLA ") and not label.endswith(hex_color.upper())
    name, hex_color = petg[0]
    label = resolve_label("PETG", "GFG99", hex_color, lookups)
    assert label.startswith("Generic PETG ") and not label.endswith(hex_color.upper())


@pytest.mark.parametrize(
    ("idx", "material", "manufacturer"),
    [
        ("GFL03", "PLA+", "eSUN"),
        ("GFL04", "PLA", "Overture"),
        ("GFL05", "PLA Matte", "Overture"),
        ("GFL01", "PolyTerra PLA", "Polymaker"),
    ],
)
def test_third_party_and_awkward_series_point_at_their_own_rows(idx, material, manufacturer):
    assert FILAMENT_COLOUR_ROWS[idx] == (manufacturer, material)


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
    colours |= {row["name"] for row in bambu_filament_data.load()["colours"].get(idx, [])}
    for manufacturer, colour, _hex, material in DEFAULT_COLOR_CATALOG:
        if series_color_name([ColorCandidate(colour, manufacturer, material, True)], FILAMENT_COLOUR_ROWS[idx]):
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


def test_a_series_never_borrows_another_series_rows():
    real = next(c for c in DEFAULT_COLOR_CATALOG if c[0] == "Bambu Lab" and c[3] == "PLA Matte")
    _, bambu_name, hex_color, material = real
    key = hex_color.lstrip("#").lower()
    rival = ColorCandidate("Rival Name", "Other Brand", material, True)
    bambu = ColorCandidate(bambu_name, "Bambu Lab", material, False)
    for order in ([rival, bambu], [bambu, rival]):
        lookups = LabelLookups(colors={key: order})
        assert resolve_label("PLA", "GFA01", hex_color, lookups) == f"Bambu PLA Matte {bambu_name}"
    # Overture Matte PLA takes Overture's "PLA Matte" rows, not Bambu's.
    lookups = LabelLookups(colors={key: [bambu, ColorCandidate("Over Name", "Overture", "PLA Matte", True)]})
    assert resolve_label("PLA", "GFL05", hex_color, lookups) == "Overture Matte PLA Over Name"
    # A custom ID has no key and shows the hex.
    assert resolve_label("PLA", "P1", hex_color, lookups) == f"PLA P1 #{key.upper()}"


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
        ("PAHT-CF", "GFN04", "#000000", "Bambu PAHT-CF Black"),
        ("PA-CF", "GFN04", "000000FF", "Bambu PAHT-CF Black"),
        # The catalogue's 1A1A1A is not a colour of the Bambu file: the hex.
        ("PA-CF", "GFN04", "#1A1A1A", "Bambu PAHT-CF #1A1A1A"),
        # ASA-CF now has rows (the Bambu colour file).
        ("ASA-CF", "GFB51", "#000000", "Bambu ASA-CF Black"),
        # A series with no rows in the file: no name at this hex for it.
        ("PA-CF", "GFN03", "#1A1A1A", "Bambu PA-CF #1A1A1A"),
    ],
)
def test_real_bambu_colours_for_filled_variants(family, idx, hex_color, expected):
    colors: dict[str, list[ColorCandidate]] = defaultdict(list)
    for manufacturer, name, hex_value, material in DEFAULT_COLOR_CATALOG:
        colors[hex_value.lstrip("#").lower()].append(ColorCandidate(name, manufacturer, material, True))
    assert resolve_label(family, idx, hex_color, LabelLookups(colors=colors)) == expected
