"""Tests for how queue-item filament overrides shape the job's slots in the print scheduler."""

from unittest.mock import AsyncMock, patch

import pytest

from backend.app.services.filament_matcher import JobSlot, build_ams_mapping, match_slots
from backend.app.services.print_scheduler import PrintScheduler


@pytest.fixture
def scheduler():
    return PrintScheduler()


async def _slots(scheduler, requirements, overrides=None, queue_default=True):
    import json

    with patch.object(scheduler, "_get_filament_requirements", new=AsyncMock(return_value=requirements)):
        return await scheduler._job_slots(
            None,
            archive_id=1,
            library_file_id=None,
            plate_id=None,
            filament_overrides=json.dumps(overrides) if overrides is not None else None,
            queue_default=queue_default,
        )


def _map(slots, loaded):
    return build_ams_mapping(match_slots(slots, loaded))


class TestJobSlots:
    async def test_slots_come_from_the_3mf_with_the_queue_default_flags(self, scheduler):
        reqs = [{"slot_id": 1, "type": "PLA", "color": "#000000", "tray_info_idx": "GFA00", "nozzle_id": 1}]

        assert await _slots(scheduler, reqs) == [JobSlot(1, "PLA", "GFA00", "#000000", 1, True, True)]
        assert await _slots(scheduler, reqs, queue_default=False) == [
            JobSlot(1, "PLA", "GFA00", "#000000", 1, False, False)
        ]

    async def test_override_replaces_type_and_colour_but_keeps_finish_and_nozzle(self, scheduler):
        reqs = [{"slot_id": 1, "type": "PLA", "color": "#000000", "tray_info_idx": "GFA00", "nozzle_id": 1}]
        overrides = [{"slot_id": 1, "type": "PLA", "color": "#FF0000"}]

        assert await _slots(scheduler, reqs, overrides) == [JobSlot(1, "PLA", "GFA00", "#FF0000", 1, True, True)]

    async def test_override_flags_apply_per_slot(self, scheduler):
        reqs = [
            {"slot_id": 1, "type": "PLA", "color": "#000000", "tray_info_idx": "GFA00"},
            {"slot_id": 2, "type": "PETG", "color": "#00FF00", "tray_info_idx": "GFG02"},
        ]
        overrides = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "force_color_match": False}]

        slots = await _slots(scheduler, reqs, overrides)

        # Slot 1: the finish flag follows its colour flag. Slot 2 has no override: queue default.
        assert [(s.match_colour, s.match_finish) for s in slots] == [(False, False), (True, True)]

    async def test_explicit_finish_flag_is_kept(self, scheduler):
        reqs = [{"slot_id": 1, "type": "PLA", "color": "#000000", "tray_info_idx": "GFA00"}]
        overrides = [
            {"slot_id": 1, "type": "PLA", "color": "#000000", "force_color_match": True, "force_finish_match": False}
        ]

        slots = await _slots(scheduler, reqs, overrides)

        assert (slots[0].match_colour, slots[0].match_finish) == (True, False)

    async def test_without_a_readable_3mf_the_overrides_describe_the_slots(self, scheduler):
        overrides = [{"slot_id": 2, "type": "PETG", "color": "#0000FF"}]

        assert await _slots(scheduler, None, overrides) == [JobSlot(2, "PETG", "", "#0000FF", None, True, True)]

    async def test_overridden_type_change_within_the_job(self, scheduler):
        reqs = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "tray_info_idx": ""}]
        overrides = [{"slot_id": 1, "type": "PETG", "color": "#FF0000"}]
        loaded = [{"type": "PETG", "color": "#FF0000", "global_tray_id": 0}]

        assert _map(await _slots(scheduler, reqs), loaded) == [-1]
        assert _map(await _slots(scheduler, reqs, overrides, queue_default=True), loaded) == [-1]  # finish idx empty
        assert _map(await _slots(scheduler, reqs, [{**overrides[0], "force_finish_match": False}]), loaded) == [0]

    async def test_nozzle_position_still_applies_to_an_overridden_slot(self, scheduler):
        reqs = [{"slot_id": 1, "type": "PLA", "color": "#000000", "tray_info_idx": "", "nozzle_id": 1}]
        overrides = [{"slot_id": 1, "type": "PETG", "color": "#FF0000", "force_finish_match": False}]
        loaded = [
            {"type": "PETG", "color": "#FF0000", "global_tray_id": 0, "extruder_id": 0},
            {"type": "PLA", "color": "#00FF00", "global_tray_id": 4, "extruder_id": 1},
        ]

        # PETG is only on the right nozzle; the slot is sliced for the left one.
        assert _map(await _slots(scheduler, reqs, overrides), loaded) == [-1]
