"""Choosing one catalogue name for a hex: material first, then Bambu Lab, then defaults."""

from backend.app.services.color_catalog_lookup import ColorCandidate, choose_color_name


def cand(name, manufacturer=None, material=None, is_default=False):
    return ColorCandidate(name, manufacturer, material, is_default)


def test_no_named_candidates_gives_none():
    assert choose_color_name([], "PLA") is None
    assert choose_color_name([cand("")], "PLA") is None


def test_material_match_wins_over_manufacturer_and_default():
    candidates = [
        cand("Bambu Red", "Bambu Lab", "PLA", True),
        cand("Custom Petg Red", "Other", " petg "),
    ]
    assert choose_color_name(candidates, "PETG") == "Custom Petg Red"


def test_without_a_material_match_bambu_lab_beats_a_default_entry():
    candidates = [cand("Default Red", "Other", "ABS", True), cand("Bambu Red", " bambu lab ", "ABS")]
    assert choose_color_name(candidates, "PLA") == "Bambu Red"
    assert choose_color_name(candidates, None) == "Bambu Red"


def test_default_beats_custom_when_no_manufacturer_applies():
    candidates = [cand("Custom", "Other"), cand("Default", "Other", is_default=True)]
    assert choose_color_name(candidates, None) == "Default"


def test_first_of_equal_candidates_is_kept():
    assert choose_color_name([cand("First"), cand("Second")], None) == "First"
