"""The filament catalogue behind the queue's "Filament to use" picker."""

from backend.app.services.filament_series import list_series


def find_series(series_id: str):
    return next((s for s in list_series() if s["series_id"] == series_id), None)


def test_a_series_carries_brand_family_names_and_colours():
    matte = find_series("GFA01")

    assert matte["brand"] == "Bambu Lab"
    assert matte["family"] == "PLA"
    assert matte["series"] == "Bambu PLA Matte"
    assert matte["short_name"] == "Matte"
    assert {"name": "Charcoal", "hex": "#000000", "hex2": None} in matte["colours"]


def test_a_gradient_colour_carries_its_second_colour():
    basic = find_series("GFA00")

    gradient = next(c for c in basic["colours"] if c["name"] == "Arctic Whisper")
    assert gradient["hex"] == "#9CDBD9"
    assert gradient["hex2"] == "#FFFFFF"


def test_only_the_slots_material_family_is_listed():
    families = {s["family"] for s in list_series("PLA")}

    assert families == {"PLA"}
    assert {s["series_id"] for s in list_series("PETG")} >= {"GFG00", "GFG02"}


def test_the_family_may_follow_the_brand_or_come_last_and_a_plus_is_not_part_of_it():
    assert (find_series("GFL05")["family"], find_series("GFL05")["short_name"]) == ("PLA", "Matte")
    assert (find_series("GFL03")["family"], find_series("GFL03")["short_name"]) == ("PLA", "PLA+")
    assert find_series("GFL03")["brand"] == "eSUN"


def test_a_series_that_is_only_a_family_is_named_by_it():
    assert find_series("GFB00")["short_name"] == "ABS"


def test_support_materials_and_series_without_colours_are_not_offered():
    ids = {s["series_id"] for s in list_series()}

    assert not ids & {"GFS02", "GFS03", "GFS05", "GFS06"}


def test_an_unknown_series_or_material_gives_nothing():
    assert find_series("GFX99") is None
    assert list_series("NOPE") == []


def test_a_foamed_variant_is_not_the_plain_material():
    assert find_series("GFA11")["family"] == "PLA-AERO"
    assert "GFA11" not in {s["series_id"] for s in list_series("PLA")}
    assert [s["series_id"] for s in list_series("PLA-AERO")] == ["GFA11"]
    assert find_series("GFB02")["family"] == "ASA-AERO"
