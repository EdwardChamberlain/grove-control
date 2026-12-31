"""Tests for how a queue item's per-slot settings shape the job's slots (filament match service)."""

import json
from unittest.mock import AsyncMock, patch

from backend.app.services import filament_match_service
from backend.app.services.filament_match_service import job_slots
from backend.app.services.filament_matcher import JobSlot, build_ams_mapping, match_slots


async def _slots(requirements, overrides=None):
    with patch.object(filament_match_service, "job_requirements", new=AsyncMock(return_value=requirements)):
        return await job_slots(
            None,
            archive_id=1,
            library_file_id=None,
            plate_id=None,
            filament_overrides=json.dumps(overrides) if overrides is not None else None,
        )


def _map(slots, loaded):
    return build_ams_mapping(match_slots(slots, loaded))


class TestJobSlots:
    async def test_slots_come_from_the_3mf_with_both_checks_on(self):
        reqs = [{"slot_id": 1, "type": "PLA", "color": "#000000", "tray_info_idx": "GFA00", "nozzle_id": 1}]

        assert await _slots(reqs) == [JobSlot(1, "PLA", "GFA00", "#000000", 1, True, True)]

    async def test_override_replaces_type_and_colour_but_keeps_finish_and_nozzle(self):
        reqs = [{"slot_id": 1, "type": "PLA", "color": "#000000", "tray_info_idx": "GFA00", "nozzle_id": 1}]
        overrides = [{"slot_id": 1, "type": "PLA", "color": "#FF0000"}]

        assert await _slots(reqs, overrides) == [JobSlot(1, "PLA", "GFA00", "#FF0000", 1, True, True)]

    async def test_flags_apply_per_slot_and_a_missing_flag_means_on(self):
        reqs = [
            {"slot_id": 1, "type": "PLA", "color": "#000000", "tray_info_idx": "GFA00"},
            {"slot_id": 2, "type": "PETG", "color": "#00FF00", "tray_info_idx": "GFG02"},
        ]
        overrides = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "force_color_match": False}]

        slots = await _slots(reqs, overrides)

        # Slot 1 turned colour off only: finish is not derived from it. Slot 2 has no entry: both on.
        assert [(s.match_colour, s.match_series) for s in slots] == [(False, True), (True, True)]

    async def test_explicit_finish_flag_is_kept(self):
        reqs = [{"slot_id": 1, "type": "PLA", "color": "#000000", "tray_info_idx": "GFA00"}]
        overrides = [
            {"slot_id": 1, "type": "PLA", "color": "#000000", "force_color_match": True, "force_series_match": False}
        ]

        slots = await _slots(reqs, overrides)

        assert (slots[0].match_colour, slots[0].match_series) == (True, False)

    async def test_a_malformed_flag_means_on(self):
        reqs = [{"slot_id": 1, "type": "PLA", "color": "#000000", "tray_info_idx": "GFA00"}]
        overrides = [{"slot_id": 1, "force_color_match": "false", "force_series_match": 0}]

        slots = await _slots(reqs, overrides)

        assert (slots[0].match_colour, slots[0].match_series) == (True, True)

    async def test_pinned_tray_is_a_strict_non_negative_int(self):
        reqs = [{"slot_id": i, "type": "PLA", "color": "#000000"} for i in (1, 2, 3, 4)]
        overrides = [
            {"slot_id": 1, "pinned_tray_id": 5},
            {"slot_id": 2, "pinned_tray_id": True},
            {"slot_id": 3, "pinned_tray_id": "5"},
            {"slot_id": 4, "pinned_tray_id": -1},
        ]

        assert [s.pinned_tray_id for s in await _slots(reqs, overrides)] == [5, None, None, None]

    async def test_without_a_readable_3mf_the_overrides_describe_the_slots(self):
        overrides = [{"slot_id": 2, "type": "PETG", "color": "#0000FF"}]

        assert await _slots(None, overrides) == [JobSlot(2, "PETG", "", "#0000FF", None, True, True)]

    async def test_a_job_with_no_readable_slots_has_no_slots(self):
        assert await _slots(None) == []

    async def test_overridden_type_change_within_the_job(self):
        reqs = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "tray_info_idx": ""}]
        overrides = [{"slot_id": 1, "type": "PETG", "color": "#FF0000"}]
        loaded = [{"type": "PETG", "color": "#FF0000", "global_tray_id": 0}]

        assert _map(await _slots(reqs), loaded) == [-1]
        assert _map(await _slots(reqs, overrides), loaded) == [-1]  # finish idx empty
        assert _map(await _slots(reqs, [{**overrides[0], "force_series_match": False}]), loaded) == [0]

    async def test_nozzle_position_still_applies_to_an_overridden_slot(self):
        reqs = [{"slot_id": 1, "type": "PLA", "color": "#000000", "tray_info_idx": "", "nozzle_id": 1}]
        overrides = [{"slot_id": 1, "type": "PETG", "color": "#FF0000", "force_series_match": False}]
        loaded = [
            {"type": "PETG", "color": "#FF0000", "global_tray_id": 0, "extruder_id": 0},
            {"type": "PLA", "color": "#00FF00", "global_tray_id": 4, "extruder_id": 1},
        ]

        # PETG is only on the right nozzle; the slot is sliced for the left one.
        assert _map(await _slots(reqs, overrides), loaded) == [-1]
