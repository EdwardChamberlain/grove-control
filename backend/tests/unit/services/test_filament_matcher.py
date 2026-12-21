"""The filament matcher: explicit yes/no checks, all slots solved together."""

import pytest

from backend.app.services.filament_matcher import (
    NO_MATCH,
    PIN_UNUSABLE,
    JobSlot,
    build_ams_mapping,
    eligible_trays,
    eligible_trays_on_nozzle,
    match_slots,
    pin_eligible,
)


def slot(slot_id=1, type="PLA", idx="GFA01", color="#FF0000", nozzle=None, series=True, colour=True):
    return JobSlot(slot_id, type, idx, color, nozzle, series, colour)


def tray(tray_id, type="PLA", idx="GFA01", color="#FF0000", extruder=None, remain=-1):
    return {
        "global_tray_id": tray_id,
        "type": type,
        "tray_info_idx": idx,
        "color": color,
        "extruder_id": extruder,
        "remain": remain,
        "ams_id": tray_id // 4,
        "tray_id": tray_id % 4,
    }


def mapping(slots, trays, **kwargs):
    return build_ams_mapping(match_slots(slots, trays, **kwargs))


# (id, slots, trays, expected mapping)
CASES = [
    ("exact match", [slot()], [tray(0)], [0]),
    ("material mismatch, series off", [slot(series=False)], [tray(0, type="PETG")], [-1]),
    ("material mismatch even with every check off", [slot(series=False, colour=False)], [tray(0, type="ABS")], [-1]),
    ("series on: the same ID implies the material, which is not compared", [slot()], [tray(0, type="PETG")], [0]),
    ("series on: a different ID of the same material is no match", [slot()], [tray(0, idx="GFA00")], [-1]),
    ("series on: another brand of the same material is no match", [slot()], [tray(0, idx="GFL03")], [-1]),
    ("series off: another series of the same material", [slot(series=False)], [tray(0, idx="GFL03")], [0]),
    ("series off: the same material, whatever the tray's ID", [slot(series=False)], [tray(0, idx="")], [0]),
    ("PA-CF family collapses, series off", [slot(type="PAHT-CF", series=False)], [tray(0, type="PA12-CF")], [0]),
    (
        "PA-CF family collapses, series on",
        [slot(type="PAHT-CF", idx="GFN04")],
        [tray(0, type="PA12-CF", idx="GFN04")],
        [0],
    ),
    ("PA-CF to plain PA is another family", [slot(type="PA-CF", series=False)], [tray(0, type="PA")], [-1]),
    ("PLA-CF is not PLA", [slot(type="PLA-CF", series=False)], [tray(0, type="PLA")], [-1]),
    ("empty tray_info_idx on the tray", [slot()], [tray(0, idx="")], [-1]),
    ("empty tray_info_idx on the job", [slot(idx="")], [tray(0)], [-1]),
    ("both tray_info_idx empty is not a match", [slot(idx="")], [tray(0, idx="")], [-1]),
    ("colour mismatch", [slot()], [tray(0, color="#FF0001")], [-1]),
    ("similar colour is not a match", [slot(color="#FF5500")], [tray(0, color="#FF5510")], [-1]),
    ("colour ignores case, hash and alpha", [slot(color="#ff0000")], [tray(0, color="FF0000FF")], [0]),
    ("clear tray is not a colour match", [slot(color="#000000")], [tray(0, color="#00000000")], [-1]),
    ("clear tray matches when colour is off", [slot(color="#000000", colour=False)], [tray(0, color="#00000000")], [0]),
    ("black tray is not a clear match", [slot(color="#00000000")], [tray(0, color="#000000FF")], [-1]),
    ("both checks off: material only", [slot(series=False, colour=False)], [tray(0, idx="X", color="#123456")], [0]),
    ("series off, colour on", [slot(series=False)], [tray(0, idx="X")], [0]),
    ("series off, colour still checked", [slot(series=False)], [tray(0, idx="X", color="#123456")], [-1]),
    ("colour off, series on", [slot(colour=False)], [tray(0, color="#123456")], [0]),
    ("colour off, series still checked", [slot(colour=False)], [tray(0, idx="X", color="#123456")], [-1]),
    ("lowest tray id wins a tie", [slot()], [tray(5), tray(2), tray(9)], [2]),
    ("a tray is never used twice", [slot(1), slot(2)], [tray(3)], [3, -1]),
    ("slots compete: the first gets the tray", [slot(1), slot(2, color="#FF0000")], [tray(3)], [3, -1]),
    (
        "a slot with a single choice is not starved",
        [slot(1, series=False, colour=False), slot(2)],
        [tray(0), tray(1, idx="GFA01")],
        [0, 1],
    ),
    (
        "an earlier slot gives way when a later one has no other tray",
        [slot(1, series=False, colour=False), slot(2, color="#00FF00")],
        [tray(0, color="#00FF00"), tray(1, color="#0000FF")],
        [1, 0],
    ),
    (
        "dual nozzle: the tray must feed the slot's extruder",
        [slot(nozzle=1)],
        [tray(0, extruder=0), tray(4, extruder=1)],
        [4],
    ),
    ("dual nozzle never falls back to the other extruder", [slot(nozzle=1)], [tray(0, extruder=0)], [-1]),
    ("a tray with no extruder does not satisfy a nozzle", [slot(nozzle=0)], [tray(0, extruder=None)], [-1]),
    ("single nozzle job ignores the extruder", [slot(nozzle=None)], [tray(0, extruder=1)], [0]),
]


@pytest.mark.parametrize(("slots", "trays", "expected"), [c[1:] for c in CASES], ids=[c[0] for c in CASES])
def test_matching_table(slots, trays, expected):
    assert mapping(slots, trays) == expected


@pytest.mark.parametrize("series_on", [True, False], ids=["series on", "series off"])
@pytest.mark.parametrize("colour_on", [True, False], ids=["colour on", "colour off"])
@pytest.mark.parametrize("same_id", [True, False], ids=["same ID", "other ID"])
@pytest.mark.parametrize("same_material", [True, False], ids=["same material", "other material"])
@pytest.mark.parametrize("same_colour", [True, False], ids=["same colour", "other colour"])
def test_every_combination_of_the_per_slot_levels(series_on, colour_on, same_id, same_material, same_colour):
    """Series on compares the ID alone; series off compares the material alone; colour is independent."""
    job = slot(type="PLA", idx="GFA01", color="#FF0000", series=series_on, colour=colour_on)
    loaded = tray(
        0,
        type="PLA" if same_material else "PETG",
        idx="GFA01" if same_id else "GFL03",
        color="#FF0000" if same_colour else "#00FF00",
    )
    level_ok = same_id if series_on else same_material
    colour_ok = same_colour or not colour_on

    assert mapping([job], [loaded]) == ([0] if level_ok and colour_ok else [-1])


@pytest.mark.parametrize("job_idx", ["", "  "])
def test_series_on_needs_an_id_on_both_sides(job_idx):
    assert mapping([slot(idx=job_idx)], [tray(0, idx="")]) == [-1]
    assert mapping([slot(idx=job_idx)], [tray(0, idx="GFA01")]) == [-1]
    assert mapping([slot(idx="GFA01")], [tray(0, idx=job_idx)]) == [-1]
    # With series off the same pair of empty IDs is just PLA and PLA.
    assert mapping([slot(idx=job_idx, series=False)], [tray(0, idx="")]) == [0]


def test_filament_switcher_skips_the_nozzle_check():
    slots, trays = [slot(nozzle=1)], [tray(0, extruder=0)]

    assert mapping(slots, trays, fts_installed=False) == [-1]
    assert mapping(slots, trays, fts_installed=True) == [0]


def test_prefer_lowest_orders_passing_trays_before_the_tray_id():
    trays = [tray(0, remain=80), tray(1, remain=30), tray(2, remain=60)]

    def by_remain(t):
        return t["remain"]

    assert mapping([slot()], trays) == [0]
    assert mapping([slot()], trays, prefer_key=by_remain) == [1]
    assert mapping([slot(1), slot(2)], trays, prefer_key=by_remain) == [1, 2]


def test_equal_prefer_keys_fall_back_to_the_lowest_tray_id():
    trays = [tray(7, remain=50), tray(3, remain=50)]

    assert mapping([slot()], trays, prefer_key=lambda t: t["remain"]) == [3]


def test_prefer_lowest_never_picks_a_tray_that_fails_a_check():
    trays = [tray(0, remain=5, color="#00FF00"), tray(1, remain=90)]

    assert mapping([slot()], trays, prefer_key=lambda t: t["remain"]) == [1]


def test_pinned_tray_only_needs_the_same_material():
    slots = [slot(series=True, colour=True, nozzle=1)]
    trays = [tray(0, idx="OTHER", color="#123456", extruder=0), tray(4, extruder=1)]

    result = match_slots(slots, trays, pins={1: 0})

    assert result[0].tray["global_tray_id"] == 0
    assert result[0].reason is None


def test_pin_to_another_material_is_unusable_even_with_the_same_series_ID():
    result = match_slots([slot()], [tray(0, type="PETG")], pins={1: 0})

    assert result[0].tray is None
    assert result[0].reason == PIN_UNUSABLE


def test_pin_to_a_missing_tray_is_unusable():
    assert match_slots([slot()], [tray(0)], pins={1: 9})[0].reason == PIN_UNUSABLE


def test_two_pins_to_one_tray_second_is_unusable():
    result = match_slots([slot(1), slot(2)], [tray(0)], pins={1: 0, 2: 0})

    assert [r.reason for r in result] == [None, PIN_UNUSABLE]


def test_a_pinned_tray_is_taken_from_the_other_slots():
    slots = [slot(1, series=False, colour=False), slot(2, series=False, colour=False)]
    trays = [tray(0), tray(1)]

    assert mapping(slots, trays, pins={2: 0}) == [1, 0]


def test_unmatched_slot_carries_a_reason():
    result = match_slots([slot()], [])

    assert result[0].tray is None
    assert result[0].reason == NO_MATCH


def test_mapping_is_indexed_by_slot_id_and_none_without_slots():
    assert mapping([slot(3)], [tray(2)]) == [-1, -1, 2]
    assert build_ams_mapping([]) is None


class TestEligibleTrays:
    """The trays a pin may offer are the matcher's own pin rule, not a second one."""

    TRAYS = [
        tray(0, type="PLA", idx="GFA00", color="#FFFFFF", extruder=1),
        tray(1, type="PETG", idx="GFG00", extruder=1),
        tray(2, type="PA12-CF", idx="GFN04", extruder=0),
        tray(3, type="PLA", idx="P1234", color="#00FF00", extruder=0),
    ]

    @staticmethod
    def ids(trays):
        return [t["global_tray_id"] for t in trays]

    def test_the_material_family_decides_and_series_and_colour_do_not(self):
        s = slot(type="PLA", idx="GFA01", color="#FF0000")  # a series and colour no tray has
        assert self.ids(eligible_trays(s, self.TRAYS)) == [0, 3]

    def test_the_pa_cf_family_is_one_material(self):
        assert self.ids(eligible_trays(slot(type="PAHT-CF"), self.TRAYS)) == [2]

    def test_an_empty_slot_material_offers_nothing(self):
        assert eligible_trays(slot(type=""), self.TRAYS) == []

    def test_a_pin_may_be_on_the_other_nozzle(self):
        # A pin is an override: the matcher honours it whatever nozzle the tray feeds (#1722).
        assert self.ids(eligible_trays(slot(type="PLA", nozzle=1), self.TRAYS)) == [0, 3]
        result = match_slots([slot(type="PLA", nozzle=1)], self.TRAYS, pins={1: 3})[0]
        assert result.tray is not None

    def test_on_a_nozzle_a_dual_nozzle_slot_is_only_offered_trays_on_its_nozzle(self):
        assert self.ids(eligible_trays_on_nozzle(slot(type="PLA", nozzle=1), self.TRAYS)) == [0]
        assert self.ids(eligible_trays_on_nozzle(slot(type="PLA", nozzle=0), self.TRAYS)) == [3]
        assert self.ids(eligible_trays_on_nozzle(slot(type="PLA"), self.TRAYS)) == [0, 3]

    def test_a_filament_switcher_lifts_the_nozzle_check_as_it_does_for_matching(self):
        s = slot(type="PLA", nozzle=1)
        assert self.ids(eligible_trays_on_nozzle(s, self.TRAYS, fts_installed=True)) == [0, 3]

    def test_every_tray_the_pin_rule_accepts_is_honoured_by_match_slots_and_no_other(self):
        s = slot(type="PLA", idx="GFA01", color="#FF0000")
        eligible = set(self.ids(eligible_trays(s, self.TRAYS)))
        for t in self.TRAYS:
            result = match_slots([s], self.TRAYS, pins={1: t["global_tray_id"]})[0]
            assert (result.reason is None) == (t["global_tray_id"] in eligible)
            assert pin_eligible(s, t) == (t["global_tray_id"] in eligible)

    def test_a_tray_with_no_extruder_is_not_eligible_for_a_nozzle_slot(self):
        # The matcher's rule, the same one dispatch applies: no extruder is not "any extruder".
        # This is a printer with no ams_extruder_map, or a single-nozzle model in a cross-model job.
        no_extruder = [tray(0, type="PLA", extruder=None), tray(1, type="PLA", extruder=1)]
        assert self.ids(eligible_trays_on_nozzle(slot(type="PLA", nozzle=1), no_extruder)) == [1]
        assert eligible_trays_on_nozzle(slot(type="PLA", nozzle=0), no_extruder) == []
        # A slot with no nozzle (a single-nozzle job) does not care.
        assert self.ids(eligible_trays_on_nozzle(slot(type="PLA"), no_extruder)) == [0, 1]
        # Dispatch agrees: an unpinned slot never matches a tray with no extruder.
        result = match_slots([slot(type="PLA", nozzle=0, series=False, colour=False)], no_extruder)[0]
        assert result.reason == NO_MATCH


def test_duplicate_slot_ids_are_rejected():
    with pytest.raises(ValueError, match="unique"):
        match_slots([slot(1), slot(1, type="PETG")], [tray(0)])
