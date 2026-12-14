"""The shipped Bambu colour file and the lookup that reads it."""

import json
import re
from collections import Counter

import pytest

from backend.app.services.filament_label import LabelLookups, resolve_color, resolve_label
from backend.app.utils import bambu_filament_data as data
from backend.app.utils.preset_names import BUILTIN_FILAMENT_NAMES, FILAMENT_COLOUR_ROWS

_NO_LOOKUPS = LabelLookups()


def test_the_file_has_the_expected_shape():
    raw = json.loads(data.DATA_FILE.read_text(encoding="utf-8"))
    assert set(raw) == {"_meta", "presets", "colours"}
    meta = raw["_meta"]
    for key in (
        "source",
        "presets_source",
        "source_sha256",
        "upstream_commit",
        "retrieved",
        "licence",
        "trimmed",
        "refresh",
    ):
        assert key in meta
    assert meta["source"].startswith("https://raw.githubusercontent.com/SoftFever/OrcaSlicer/")
    assert "AGPL" in meta["licence"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", meta["retrieved"])
    assert re.fullmatch(r"[0-9a-f]{64}", meta["source_sha256"])
    assert raw["presets"] and raw["colours"]
    for series, name in raw["presets"].items():
        assert re.fullmatch(r"GF[A-Z]\d{2}", series), series
        assert name.startswith("Bambu "), series
    for series, rows in raw["colours"].items():
        assert re.fullmatch(r"GF[A-Z]\d{2}", series), series
        assert rows, series
        for row in rows:
            assert set(row) == {"name", "type", "rgba"}, row
            assert row["name"] == row["name"].strip() and row["name"], row
            assert row["type"] in {"single", "gradient", "multi"}, row
            assert row["rgba"] and all(re.fullmatch(r"[0-9A-F]{8}", c) for c in row["rgba"]), row
            assert (len(row["rgba"]) == 1) == (row["type"] == "single"), row


def test_every_series_in_the_colour_file_has_a_series_name():
    missing = sorted(set(data.load()["colours"]) - set(BUILTIN_FILAMENT_NAMES))
    assert not missing, f"colour-file IDs with no name in BUILTIN_FILAMENT_NAMES: {missing}"


def test_every_bambu_preset_in_the_file_is_in_the_series_table_with_the_same_name():
    for series, name in data.load()["presets"].items():
        assert BUILTIN_FILAMENT_NAMES.get(series) == name, series


def test_every_series_with_rows_in_the_file_resolves_from_the_file_not_the_catalogue():
    for series in data.load()["colours"]:
        assert data.has_series(series)
        assert FILAMENT_COLOUR_ROWS[series] is None, f"{series} would be named from two places"


def test_colour_names_are_unique_within_a_series_and_labels_across_the_file():
    labels: dict[str, str] = {}
    for series, rows in data.load()["colours"].items():
        names = Counter(row["name"].lower() for row in rows)
        assert not [n for n, c in names.items() if c > 1], series
        for row in rows:
            label = f"{BUILTIN_FILAMENT_NAMES[series]} {row['name']}".lower()
            assert labels.setdefault(label, series) == series, f"{label!r}: {series} and {labels[label]}"


@pytest.mark.parametrize(
    ("series", "colour", "expected"),
    [
        # A series' own name beats the generic "Clear" for alpha 00; an alpha FF black is its own colour.
        ("GFS05", "00000000", "Nature"),
        ("GFS05", "000000FF", "Black"),
        ("GFS05", "#000000", "Black"),
        ("GFS04", "F0F1A880", "Clear"),  # the series' own name, which is also "Clear"
        ("GFS02", "#FFFFFF", "White"),
        ("GFA18", "#FFFFFF", "White"),
        ("GFA06", "F4A925FF", "Gold"),
        ("GFA05", "#E5B03D", "Gold"),
        # The same hex is named by the series it is in.
        ("GFA00", "#FFFFFF", "Jade White"),
        ("GFA01", "#FFFFFF", "Ivory White"),
        # Alpha is exact: the colour at another alpha is not that colour. Alpha 00 with no row is Clear.
        ("GFS05", "000000AA", "#000000"),
        ("GFA01", "FFFFFF00", "Clear"),
        # No row: the hex.
        ("GFA18", "#123456", "#123456"),
    ],
)
def test_resolve_color_for_a_series_in_the_file(series, colour, expected):
    assert resolve_color(colour, series, {}) == expected


def test_a_series_with_its_own_alpha_00_name_wins_and_one_without_still_gets_clear():
    assert resolve_label("PLA", "GFS05", "#00000000", _NO_LOOKUPS) == "Bambu Support For PLA/PETG Nature"
    assert resolve_label("PLA", "GFA00", "#FFFFFF00", _NO_LOOKUPS) == "Bambu PLA Basic Clear"
    # Not in the file at all (a third-party and a generic series): the generic rule, as before.
    assert resolve_label("PLA", "GFL99", "#00000000", _NO_LOOKUPS) == "Generic PLA Clear"
    assert resolve_label("PLA", "P123", "#00000000", _NO_LOOKUPS) == "PLA P123 Clear"


def test_a_six_digit_colour_means_alpha_ff():
    assert data.colour_name("GFS05", "000000", None) == data.colour_name("GFS05", "000000", "ff") == "Black"
    assert data.colour_name("GFS05", "000000", "00") == "Nature"
    assert data.colour_name("GFS05", "", None) is None
    assert data.colour_name(None, "000000", None) is None


def test_only_series_in_the_file_use_it():
    assert not data.has_series("GFL03") and not data.has_series("") and not data.has_series(None)
    assert data.colour_name("GFL03", "FFFFFF", None) is None


def test_multi_colour_rows_name_their_first_colour_only_when_it_is_unambiguous():
    rows = data.load()["colours"]["GFA05"]
    multi = [r for r in rows if r["type"] != "single"]
    assert multi, "the Silk series has multi-colour and gradient rows"
    # Unambiguous first colour: named by its row.
    aurora = next(r for r in multi if r["name"] == "Aurora Purple")
    assert resolve_color(aurora["rgba"][0], "GFA05", {}) == "Aurora Purple"
    # Not the second colour of the same row.
    assert resolve_color(aurora["rgba"][1], "GFA05", {}) == f"#{aurora['rgba'][1][:6]}"
    # Two rows share the first colour 0047BB: neither is used, the hex shows.
    assert {r["name"] for r in multi if r["rgba"][0] == "0047BBFF"} == {"Midnight Blaze", "Neon City"}
    assert resolve_color("0047BBFF", "GFA05", {}) == "#0047BB"


def test_a_single_colour_row_beats_a_multi_colour_row_with_the_same_first_colour(monkeypatch):
    fake = {
        "colours": {
            "GFA05": [
                {"name": "Plain", "type": "single", "rgba": ["112233FF"]},
                {"name": "Swirl", "type": "multi", "rgba": ["112233FF", "445566FF"]},
                {"name": "Dup A", "type": "single", "rgba": ["AAAAAAFF"]},
                {"name": "Dup B", "type": "single", "rgba": ["AAAAAAFF"]},
            ]
        }
    }
    monkeypatch.setattr(data, "load", lambda: fake)
    data._index.cache_clear()
    try:
        assert data.colour_name("GFA05", "112233", None) == "Plain"
        assert data.colour_name("GFA05", "445566", None) is None
        assert data.colour_name("GFA05", "AAAAAA", None) is None  # two names for one colour: skipped
    finally:
        data._index.cache_clear()


def test_the_refresh_script_trims_orca_rows_to_the_shipped_shape():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[3] / "scripts" / "update_bambu_filament_data.py"
    spec = importlib.util.spec_from_file_location("update_bambu_filament_data", path)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    raw = {
        "data": [
            {
                "fila_id": "GFX01",
                "fila_color_type": "单色",
                "fila_color_name": {"en": " Red ", "de": "Rot"},
                "fila_color": ["#aabbccff"],
                "fila_color_code": "1",
            },
            {
                "fila_id": "GFX01",
                "fila_color_type": "渐变色",
                "fila_color_name": {"en": "Fade"},
                "fila_color": ["#00000000", "#FFFFFFFF"],
            },
        ]
    }
    assert script.colours(raw) == {
        "GFX01": [
            {"name": "Fade", "type": "gradient", "rgba": ["00000000", "FFFFFFFF"]},
            {"name": "Red", "type": "single", "rgba": ["AABBCCFF"]},
        ]
    }
    with pytest.raises(ValueError):
        script.colours({"data": [{**raw["data"][0], "fila_color": ["#abc"]}]})


def _script():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[3] / "scripts" / "update_bambu_filament_data.py"
    spec = importlib.util.spec_from_file_location("update_bambu_filament_data", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_refresh_script_votes_the_preset_id_over_stray_profiles():
    script = _script()
    # Orca's "Bambu PLA Basic" has three profiles that carry another preset's setting_id, and the
    # stray one can be listed first.
    series, warnings = script.vote("Bambu PLA Basic", ["GFSA04_01", "GFSA00_04", "GFSA00_05", "GFSA00", "GFSA04_02"])
    assert series == "GFA00"
    assert len(warnings) == 1 and "GFA04" in warnings[0]
    # No disagreement, no warning.
    assert script.vote("Bambu ABS", ["GFSB00_07", "GFSB00"]) == ("GFB00", [])


def test_the_refresh_script_refuses_a_tie_and_an_unexpected_setting_id():
    script = _script()
    with pytest.raises(ValueError, match="tie"):
        script.vote("Bambu PA-CF", ["GFSN03_01", "GFSN00_01"])
    with pytest.raises(ValueError, match="unexpected"):
        script.vote("Bambu X", ["P123"])
    with pytest.raises(ValueError, match="no setting_id"):
        script.vote("Bambu X", [])
