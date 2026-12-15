"""The shipped Bambu Studio copy, Grove's corrections and the merged lookup."""

import json
import re
from collections import Counter

import pytest

from backend.app.services.filament_label import resolve_color, resolve_label
from backend.app.utils import filament_data as data
from backend.app.utils.preset_names import BUILTIN_FILAMENT_NAMES

_SERIES = re.compile(r"GF[A-Z]\d{2}")
_CORRECTED = re.compile(r"O?GF[A-Z]\d{2}")  # Orca generates OGFL99 at runtime


def _orca(**colours):
    return {"presets": {"GFA00": "Bambu PLA Basic"}, "colours": dict(colours)}


def _row(name, *rgba, kind="single"):
    return {"name": name, "type": kind, "rgba": list(rgba)}


# ---------------------------------------------------------------- the pristine copy


def test_the_upstream_copy_has_the_expected_shape():
    raw = json.loads(data.DATA_FILE.read_text(encoding="utf-8"))
    assert set(raw) == {"_meta", "presets", "colours"}
    meta = raw["_meta"]
    for key in (
        "upstream",
        "sources",
        "source",
        "presets_source",
        "source_sha256",
        "profile_pack_version",
        "upstream_commit",
        "retrieved",
        "licence",
        "trimmed",
    ):
        assert key in meta
    # Bambu Studio is the upstream; Orca is only a documented optional second source, not shipped.
    assert meta["upstream"] == ["Bambu Studio"]
    assert [m["name"] for m in meta["sources"]] == ["Bambu Studio"]
    assert "Bambu Studio" in meta["description"] and "BambuStudio" in meta["licence"]
    assert meta["source"].startswith("https://raw.githubusercontent.com/bambulab/BambuStudio/")
    assert "SoftFever" not in json.dumps(meta)
    assert re.fullmatch(r"\d{2}\.\d{2}\.\d{2}\.\d{2}", meta["profile_pack_version"])
    assert "AGPL" in meta["licence"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", meta["retrieved"])
    assert re.fullmatch(r"[0-9a-f]{64}", meta["source_sha256"])
    assert raw["presets"] and raw["colours"]
    for series, name in raw["presets"].items():
        assert _SERIES.fullmatch(series), series
        assert name.startswith("Bambu "), series
    for series, rows in raw["colours"].items():
        assert _SERIES.fullmatch(series), series
        for row in rows:
            assert set(row) == {"name", "type", "rgba"}, row
            assert row["name"] == row["name"].strip() and row["name"], row
            assert row["type"] in {"single", "gradient", "multi"}, row
            assert row["rgba"] and all(re.fullmatch(r"[0-9A-F]{8}", c) for c in row["rgba"]), row
            assert (len(row["rgba"]) == 1) == (row["type"] == "single"), row


def test_the_upstream_copy_has_at_least_the_rows_it_shipped_with():
    raw = data.load()
    assert sum(len(rows) for rows in raw["colours"].values()) >= 342
    assert len(raw["colours"]) >= 48 and len(raw["presets"]) >= 51
    # Series that only Bambu Studio has (Orca's older tables lack them), and their series names.
    assert raw["presets"]["GFA20"] == "Bambu PLA Palette"
    assert raw["presets"]["GFU06"].startswith("Bambu TPU 75A")
    assert {r["name"] for r in raw["colours"]["GFA20"]} == {"Cyan", "Key", "Magenta", "White", "Yellow"}
    assert len(raw["colours"]["GFU06"]) == 10 and len(raw["colours"]["GFG03"]) >= 9
    for series in ("GFA20", "GFU06"):
        assert BUILTIN_FILAMENT_NAMES[series] == raw["presets"][series]
    assert "GFG03" in BUILTIN_FILAMENT_NAMES


def test_the_corrections_file_has_the_expected_shape():
    raw = json.loads(data.CORRECTIONS_FILE.read_text(encoding="utf-8"))
    assert set(raw) == {"_meta", "presets", "colours"}
    for kind in ("presets", "colours"):
        for entry in raw[kind]:
            assert entry["action"] in data.ACTIONS, entry
            assert _CORRECTED.fullmatch(entry["series"]), entry
            for key in ("reason", "source", "date"):
                assert entry[key].strip(), f"{key} is required: {entry}"
            assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["date"]), entry
            if entry["action"] != "remove":
                assert entry["name"].strip() and entry["name"] == " ".join(entry["name"].split()), entry
            if kind == "colours":
                assert re.fullmatch(r"[0-9A-F]{8}", entry["rgba"]), entry
            assert set(entry) <= data.CORRECTION_FIELDS, entry
    # Third-party rows come from the catalogue Grove shipped before this change.
    assert {e["source"] for e in raw["colours"]} == {"grove default catalogue before #455"}


# ---------------------------------------------------------------- the merged table


def test_every_series_in_the_merged_colours_has_a_series_name():
    missing = sorted(set(data.table().colours) - set(BUILTIN_FILAMENT_NAMES))
    assert not missing, f"colour IDs with no series name: {missing}"


def test_every_orca_preset_is_in_the_series_table_with_the_same_name_unless_corrected():
    corrected = {e["series"] for e in data.load_corrections()["presets"]}
    for series, name in data.load()["presets"].items():
        assert series in corrected or BUILTIN_FILAMENT_NAMES.get(series) == name, series


def test_every_series_with_colours_resolves_a_row_of_its_own():
    for series, rows in data.table().colours.items():
        assert data.has_colours(series)
        row = next(r for r in rows if r["type"] == "single")
        rgba = row["rgba"][0]
        assert data.colour_name(series, rgba[:6], rgba[6:]) == row["name"], series


def test_third_party_and_generic_series_names_live_in_the_data_files():
    assert BUILTIN_FILAMENT_NAMES["GFL03"] == "eSUN PLA+"
    assert BUILTIN_FILAMENT_NAMES["GFL99"] == "Generic PLA"
    assert "GFL03" not in data.load()["presets"]
    assert {e["series"] for e in data.load_corrections()["presets"]} >= {"GFL03", "GFL99", "GFB60"}
    # The Generic presets have no colour names at all.
    assert not any(data.has_colours(s) for s in ("GFL99", "GFG99", "GFB99", "GFU99"))


def test_colour_names_are_unique_within_a_series_and_labels_across_the_merged_table():
    labels: dict[str, str] = {}
    for series, rows in data.table().colours.items():
        names = Counter(row["name"].lower() for row in rows)
        assert not [n for n, c in names.items() if c > 1], series
        for row in rows:
            label = f"{BUILTIN_FILAMENT_NAMES[series]} {row['name']}".lower()
            assert labels.setdefault(label, series) == series, f"{label!r}: {series} and {labels[label]}"


# Colours that two names of one series claim, deliberately left unnamed: two multi-colour rows share a
# first colour, so neither can be told apart (the rule skips them). Anything new fails the test below.
_SKIPPED = {("GFA05", "0047BB")}


def test_an_rgb6_collision_within_a_series_can_always_be_told_apart_by_alpha():
    for series, colours in data.ambiguous_colours().items():
        for rgb6, candidates in colours.items():
            if (series, rgb6) in _SKIPPED:
                assert data.colour_name(series, rgb6, "FF") is None
                continue
            alphas = [a for a, _n in candidates]
            assert len(alphas) == len(set(alphas)), f"{series} {rgb6} collides on alpha too: {candidates}"
            for alpha, name in candidates:
                assert data.colour_name(series, rgb6, alpha) == name
            assert data.colour_name(series, rgb6, None) is None  # 6 digits cannot choose


@pytest.mark.parametrize(
    ("series", "colour", "expected"),
    [
        # A series' own name beats the generic "Clear" for alpha 00; an alpha FF black is its own colour.
        ("GFS05", "00000000", "Nature"),
        ("GFS05", "000000FF", "Black"),
        ("GFS04", "F0F1A880", "Clear"),  # the series' own name, which is also "Clear"
        ("GFS02", "#FFFFFF", "White"),
        ("GFA18", "#FFFFFF", "White"),
        ("GFA06", "F4A925FF", "Gold"),
        ("GFA05", "#E5B03D", "Gold"),
        # The same hex is named by the series it is in.
        ("GFA00", "#FFFFFF", "Jade White"),
        ("GFA01", "#FFFFFF", "Ivory White"),
        # The alpha does not matter unless the series has two names for the RGB.
        ("GFA00", "FFFFFF80", "Jade White"),
        ("GFA00", "FFFFFFFF", "Jade White"),
        ("GFG01", "8E8E8E80", "Translucent Gray"),
        ("GFG01", "#8E8E8E", "Translucent Gray"),
        # A collision with no alpha stays a hex; with an alpha that matches no row, too.
        ("GFS05", "#000000", "#000000"),
        ("GFS05", "000000AA", "#000000"),
        ("GFC00", "00000000", "Transparent"),
        ("GFC00", "000000FF", "Black"),
        # Alpha 00 only takes an alpha-00 row; otherwise it is Clear, never a solid colour's name.
        ("GFA01", "FFFFFF00", "Clear"),
        # No row: the hex.
        ("GFA18", "#123456", "#123456"),
    ],
)
def test_resolve_color_for_a_series_in_the_data(series, colour, expected):
    assert resolve_color(colour, series) == expected


def test_a_series_with_its_own_alpha_00_name_wins_and_one_without_still_gets_clear():
    assert resolve_label("PLA", "GFS05", "#00000000") == "Bambu Support For PLA/PETG Nature"
    assert resolve_label("PLA", "GFA00", "#FFFFFF00") == "Bambu PLA Basic Clear"
    assert resolve_label("PLA", "GFL99", "#00000000") == "Generic PLA Clear"
    assert resolve_label("PLA", "P123", "#00000000") == "PLA P123 Clear"


def test_colour_name_inputs():
    assert data.colour_name("GFA00", "FFFFFF", None) == data.colour_name("GFA00", "ffffff", "ff") == "Jade White"
    assert data.colour_name("GFA00", "", None) is None
    assert data.colour_name(None, "FFFFFF", None) is None
    assert data.colour_name("GFL99", "FFFFFF", None) is None
    assert not data.has_colours("") and not data.has_colours(None)


def test_multi_colour_rows_name_their_first_colour_only_when_it_is_unambiguous():
    rows = data.table().colours["GFA05"]
    multi = [r for r in rows if r["type"] != "single"]
    assert multi, "the Silk series has multi-colour and gradient rows"
    aurora = next(r for r in multi if r["name"] == "Aurora Purple")
    assert resolve_color(aurora["rgba"][0], "GFA05") == "Aurora Purple"
    assert resolve_color(aurora["rgba"][1], "GFA05") == f"#{aurora['rgba'][1][:6]}"  # not the second colour
    assert {r["name"] for r in multi if r["rgba"][0][:6] == "0047BB"} == {"Midnight Blaze", "Neon City"}
    assert resolve_color("0047BBFF", "GFA05") == "#0047BB"


def _with_table(monkeypatch, orca, corrections=None):
    monkeypatch.setattr(data, "table", lambda: data.merge(orca, corrections or {}))
    data._index.cache_clear()


@pytest.fixture(autouse=True)
def _fresh_index():
    data._index.cache_clear()
    yield
    data._index.cache_clear()


def test_a_single_colour_row_beats_a_multi_colour_row_with_the_same_first_colour(monkeypatch):
    orca = _orca(
        GFA05=[
            _row("Plain", "112233FF"),
            _row("Swirl", "112233FF", "445566FF", kind="multi"),
            _row("Dup A", "AAAAAAFF"),
            _row("Dup B", "AAAAAAFF"),
        ]
    )
    _with_table(monkeypatch, orca)
    assert data.colour_name("GFA05", "112233", None) == "Plain"
    assert data.colour_name("GFA05", "445566", None) is None
    assert data.colour_name("GFA05", "AAAAAA", "FF") is None  # two names, same alpha: unresolvable


# ---------------------------------------------------------------- corrections


def _entry(action, series="GFA00", name=None, rgba=None):
    entry = {"series": series, "action": action, "reason": "r", "source": "s", "date": "2026-01-01"}
    if name:
        entry["name"] = name
    if rgba:
        entry["rgba"] = rgba
    return entry


def test_corrections_win_over_upstream_and_can_add_replace_and_remove():
    orca = _orca(GFA00=[_row("Jade White", "FFFFFFFF"), _row("Black", "000000FF")])
    merged = data.merge(
        orca,
        {
            "presets": [
                _entry("replace", "GFA00", "Bambu PLA Basic Renamed"),
                _entry("add", "GFX01", "Acme PLA"),
                _entry("remove", "GFZ99"),
            ],
            "colours": [
                _entry("replace", "GFA00", "Ivory", "FFFFFFFF"),
                _entry("remove", "GFA00", rgba="000000FF"),
                _entry("add", "GFX01", "Red", "FF0000FF"),
                _entry("add", "GFX01", "Red Again", "FF0000FF"),  # the same row: the later name wins
            ],
        },
    )
    assert merged.presets == {"GFA00": "Bambu PLA Basic Renamed", "GFX01": "Acme PLA"}
    assert merged.colours["GFA00"] == [_row("Ivory", "FFFFFFFF")]
    assert merged.colours["GFX01"] == [_row("Red Again", "FF0000FF")]
    # A removed preset and a series whose rows are all removed disappear.
    gone = data.merge(
        orca,
        {
            "presets": [_entry("remove", "GFA00")],
            "colours": [_entry("remove", "GFA00", rgba="FFFFFFFF"), _entry("remove", "GFA00", rgba="000000FF")],
        },
    )
    assert "GFA00" not in gone.presets and "GFA00" not in gone.colours
    # The pristine input is not changed.
    assert orca["colours"]["GFA00"][0]["name"] == "Jade White"


def test_a_correction_is_what_the_lookup_sees(monkeypatch):
    orca = _orca(GFA00=[_row("Jade White", "FFFFFFFF")])
    _with_table(monkeypatch, orca, {"colours": [_entry("replace", "GFA00", "Snow", "FFFFFFFF")]})
    assert data.colour_name("GFA00", "FFFFFF", None) == "Snow"
    _with_table(monkeypatch, orca, {"colours": [_entry("remove", "GFA00", rgba="FFFFFFFF")]})
    assert data.colour_name("GFA00", "FFFFFF", None) is None


def test_a_replace_whose_target_is_missing_fails_loudly():
    orca = _orca(GFA00=[_row("Jade White", "FFFFFFFF")])
    with pytest.raises(ValueError, match="no such row"):
        data.merge(orca, {"colours": [_entry("replace", "GFA00", "Snow", "112233FF")]})
    with pytest.raises(ValueError, match="no such row"):
        data.merge(orca, {"colours": [_entry("replace", "GFNONE", "Snow", "112233FF")]})
    with pytest.raises(ValueError, match="no such preset"):
        data.merge(orca, {"presets": [_entry("replace", "GFQ01", "Nope")]})
    # remove of something already gone stays quiet (the refresh script warns about it instead)
    data.merge(orca, {"colours": [_entry("remove", "GFA00", rgba="112233FF")], "presets": [_entry("remove", "GFQ01")]})


def test_the_shipped_files_merge_without_a_failing_correction():
    merged = data.merge(data.load(), data.load_corrections())
    assert merged == data.table()


def test_corrections_and_warnings_target_the_same_row():
    # Upstream has one row for 112233 at alpha 80: a correction with alpha FF still finds it.
    orca = _orca(GFA00=[_row("Smoke", "11223380")])
    merged = data.merge(orca, {"colours": [_entry("replace", "GFA00", "Haze", "112233FF")]})
    assert merged.colours["GFA00"] == [_row("Haze", "11223380")]
    assert data.correction_warnings(orca, {"colours": [_entry("add", "GFA00", "Haze", "112233FF")]})
    # When several rows share the RGB, the alpha picks the one.
    pair = _orca(GFA00=[_row("Black", "000000FF"), _row("Nature", "00000000")])
    merged = data.merge(pair, {"colours": [_entry("replace", "GFA00", "Clear", "00000000")]})
    assert [r["name"] for r in merged.colours["GFA00"]] == ["Black", "Clear"]
    with pytest.raises(ValueError, match="no such row"):
        data.merge(pair, {"colours": [_entry("replace", "GFA00", "X", "000000AA")]})


def test_the_shipped_corrections_do_not_touch_orca_rows():
    # Nothing shipped overrides an upstream value yet; if one does, it must say so in a test of its own.
    assert data.correction_warnings(data.load(), data.load_corrections()) == []
    assert all(e["action"] == "add" for e in data.load_corrections()["presets"] + data.load_corrections()["colours"])


def test_warnings_say_when_upstream_contains_contradicts_or_lost_a_correction():
    orca = _orca(GFA00=[_row("Jade White", "FFFFFFFF")])
    corrections = {
        "presets": [
            _entry("add", "GFA00", "Bambu PLA Basic"),  # upstream has it too
            _entry("add", "GFA00", "Something Else"),  # upstream contradicts
            _entry("replace", "GFQ01", "Gone Preset"),  # target gone
            _entry("remove", "GFQ02"),  # already gone
            _entry("add", "GFX01", "Acme PLA"),  # still needed: no warning
        ],
        "colours": [
            _entry("add", "GFA00", "Jade White", "FFFFFFFF"),
            _entry("add", "GFA00", "Snow", "FFFFFF80"),
            _entry("replace", "GFA00", "Jade White", "FFFFFFFF"),
            _entry("replace", "GFA00", "Snow", "112233FF"),
            _entry("remove", "GFA00", rgba="445566FF"),
            _entry("add", "GFA00", "Brand New", "ABCDEFFF"),
        ],
    }
    warnings = data.correction_warnings(orca, corrections)
    joined = "\n".join(warnings)
    assert len(warnings) == 9
    assert "now has it too" in joined and "contradicting it" in joined
    assert "no longer has the row it replaces" in joined and "no longer has the row it removes" in joined
    assert "now has the corrected value" in joined
    assert "GFX01" not in joined and "Brand New" not in joined
    assert all("retire it" in w for w in warnings)


def test_the_refresh_script_prints_the_warnings_and_never_writes_the_corrections(monkeypatch, tmp_path, capsys):
    script = _script()
    before = data.CORRECTIONS_FILE.read_bytes()
    raw = {
        "data": [
            {
                "fila_id": "GFA00",
                "fila_color_type": "单色",
                "fila_color_name": {"en": "Jade White"},
                "fila_color": ["#FFFFFFFF"],
            }
        ]
    }
    monkeypatch.setattr(script, "presets", lambda _src: ({"GFA00": "Bambu PLA Basic", "GFL03": "eSUN PLA+"}, "01.00"))
    monkeypatch.setattr(script, "fetch_bytes", lambda _url: json.dumps(raw).encode())
    monkeypatch.setattr(script, "OUTPUT", tmp_path / "out.json")
    assert script.main() == 0
    assert "retire it" in capsys.readouterr().err  # upstream now has the eSUN PLA+ preset we added
    assert json.loads((tmp_path / "out.json").read_text())["presets"]["GFL03"] == "eSUN PLA+"
    assert data.CORRECTIONS_FILE.read_bytes() == before


# ---------------------------------------------------------------- the refresh script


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
    # Upstream's "Bambu PLA Basic" has three profiles that carry another preset's setting_id, and the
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


def test_ogfl99_is_the_generic_pla_matte_preset_and_names_no_colours():
    entry = next(e for e in data.load_corrections()["presets"] if e["series"] == "OGFL99")
    assert entry["name"] == "Generic PLA Matte" and entry["action"] == "add"
    assert "owner 3MF" in entry["source"] and "OGFL99" in entry["reason"]
    assert "OGFL99" not in data.load()["presets"]
    assert BUILTIN_FILAMENT_NAMES["OGFL99"] == "Generic PLA Matte"
    assert not data.has_colours("OGFL99")
    assert resolve_label("PLA", "OGFL99", "#800000") == "Generic PLA Matte #800000"
    assert resolve_label("PLA", "OGFL99", "00000000") == "Generic PLA Matte Clear"
    # Only this one O-prefixed ID is shipped.
    assert [s for s in BUILTIN_FILAMENT_NAMES if s.startswith("O")] == ["OGFL99"]


def test_the_refresh_script_ships_with_one_source_and_documents_orca_as_optional():
    script = _script()
    assert [s["name"] for s in script.SOURCES] == ["Bambu Studio"]
    assert script.SOURCES[0]["colours_url"].startswith("https://raw.githubusercontent.com/bambulab/BambuStudio/master/")
    text = (script.OUTPUT.parents[3] / "scripts" / "update_bambu_filament_data.py").read_text(encoding="utf-8")
    assert '# source("OrcaSlicer"' in text  # present, commented out: adding it is one line


def test_a_second_source_only_adds_and_conflicts_warn():
    script = _script()
    first = (
        "A",
        {"GFA00": "Bambu PLA Basic", "GFA01": "Bambu PLA Matte"},
        {"GFA00": [_row("Jade White", "FFFFFFFF"), _row("Black", "000000FF")]},
    )
    second = (
        "B",
        {"GFA00": "Bambu PLA Basic Renamed", "GFA01": "Bambu PLA Matte", "GFA20": "Bambu PLA Palette"},
        {
            "GFA00": [_row("Snow", "FFFFFFFF"), _row("Black", "000000FF"), _row("Red", "FF0000FF")],
            "GFA20": [_row("Cyan", "0090DAFF")],
        },
    )
    presets, colours, warnings = script.merge_sources([first, second])
    # The first source wins: its names stay.
    assert presets["GFA00"] == "Bambu PLA Basic"
    assert {r["name"] for r in colours["GFA00"]} >= {"Jade White", "Black"} and "Snow" not in str(colours)
    # The second source adds what the first lacks.
    assert presets["GFA20"] == "Bambu PLA Palette"
    assert [r["name"] for r in colours["GFA00"]] == ["Black", "Jade White", "Red"]
    assert colours["GFA20"] == [_row("Cyan", "0090DAFF")]
    # Conflicts warn; an identical repeat is silent.
    assert len(warnings) == 2
    assert any("preset GFA00" in w and "Renamed" in w for w in warnings)
    assert any("colour GFA00 FFFFFFFF" in w and "Snow" in w for w in warnings)
    # One source alone has nothing to warn about, and two multi-colour rows of one source both stay.
    twin = (
        "A",
        {},
        {
            "GFA05": [
                _row("One", "0047BBFF", "7D1B49FF", kind="multi"),
                _row("Two", "0047BBFF", "BB22A3FF", kind="multi"),
            ]
        },
    )
    assert len(script.merge_sources([twin])[1]["GFA05"]) == 2 and not script.merge_sources([twin])[2]


def test_the_meta_the_script_writes_names_the_source_and_hashes_the_fetched_colours(monkeypatch, tmp_path):
    import hashlib

    script = _script()
    raw_bytes = json.dumps(
        {
            "data": [
                {
                    "fila_id": "GFA00",
                    "fila_color_type": "单色",
                    "fila_color_name": {"en": "Jade White"},
                    "fila_color": ["#FFFFFFFF"],
                }
            ]
        }
    ).encode()
    monkeypatch.setattr(script, "presets", lambda _src: ({"GFA00": "Bambu PLA Basic"}, "02.09.00.89"))
    monkeypatch.setattr(script, "fetch_bytes", lambda _url: raw_bytes)
    monkeypatch.setattr(script, "OUTPUT", tmp_path / "out.json")
    assert script.main() == 0
    meta = json.loads((tmp_path / "out.json").read_text())["_meta"]
    src = script.SOURCES[0]
    assert meta["upstream"] == ["Bambu Studio"] and meta["sources"][0]["name"] == "Bambu Studio"
    assert meta["source"] == src["colours_url"] and meta["sources"][0]["colours_url"] == src["colours_url"]
    assert meta["presets_source"].startswith(src["index_url"])
    assert meta["licence"].startswith("AGPL-3.0 (Bambu Studio, https://github.com/bambulab/BambuStudio)")
    assert meta["profile_pack_version"] == "02.09.00.89"
    assert meta["source_sha256"] == meta["sources"][0]["colours_sha256"] == hashlib.sha256(raw_bytes).hexdigest()
    assert meta["upstream_commit"] is None
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", meta["retrieved"])


def test_rows_within_one_source_are_never_collapsed():
    script = _script()
    # Two rows of one source with the same colours (even the same name) both stay; only a later source's
    # copy of an earlier row is merged.
    dup = ("A", {}, {"GFA05": [_row("One", "0047BBFF"), _row("One", "0047BBFF"), _row("Two", "0047BBFF")]})
    assert len(script.merge_sources([dup])[1]["GFA05"]) == 3
    later = ("B", {}, {"GFA05": [_row("One", "0047BBFF"), _row("Extra", "111111FF")]})
    colours = script.merge_sources([dup, later])[1]["GFA05"]
    assert [r["name"] for r in colours] == ["Extra", "One", "One", "Two"]
