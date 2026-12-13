"""Stored AMS-mapping pins, preview/scheduler parity and the material-hold ownership rule."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app.services.filament_matcher import JobSlot, match_slots
from backend.app.services.print_scheduler import MATERIAL_UNAVAILABLE_PREFIX, ItemMatch, PrintScheduler

TRAYS = [
    {"global_tray_id": 0, "type": "PLA", "color": "#FF0000", "tray_info_idx": "A", "extruder_id": None},
    {"global_tray_id": 1, "type": "PLA", "color": "#00FF00", "tray_info_idx": "B", "extruder_id": None},
    {"global_tray_id": 2, "type": "PETG", "color": "#FF0000", "tray_info_idx": "A", "extruder_id": None},
]


@pytest.fixture
def scheduler():
    s = PrintScheduler()
    with (
        patch("backend.app.services.print_scheduler.printer_manager") as pm,
        patch.object(s, "_build_loaded_filaments", return_value=TRAYS),
        patch.object(s, "_prefer_lowest_key", new=AsyncMock(return_value=None)),
        patch.object(s, "_fts_installed", return_value=False),
        patch.object(s, "_material_unavailable_reason", new=AsyncMock(return_value="Material not available: X")),
    ):
        pm.get_status.return_value = MagicMock()
        yield s


def _item(ams_mapping=None, waiting_reason=None):
    return SimpleNamespace(id=1, ams_mapping=ams_mapping, waiting_reason=waiting_reason)


def _slot(finish: bool, colour: bool, color="#FF0000"):
    return JobSlot(slot_id=1, type="PLA", tray_info_idx="A", color=color, match_finish=finish, match_colour=colour)


async def _match_item(s, slots, stored):
    with patch.object(s, "_item_slots", new=AsyncMock(return_value=slots)):
        return await s._match_item(MagicMock(), 3, _item(json.dumps(stored)))


async def test_stored_tray_is_kept_as_a_pin_when_both_checks_are_off(scheduler):
    # Tray 1 is not the lowest passing tray (0 is), so only a pin explains choosing it.
    result = await _match_item(scheduler, [_slot(False, False)], [1])
    assert result.mapping == [1]
    assert result.reason is None


async def test_wrong_family_pin_is_dropped_and_slot_matched_normally(scheduler):
    result = await _match_item(scheduler, [_slot(False, False)], [2])  # tray 2 is PETG
    assert result.mapping == [0]
    assert result.reason is None


@pytest.mark.parametrize("finish,colour", [(True, False), (False, True), (True, True)])
async def test_stored_tray_is_ignored_when_either_check_is_on(scheduler, finish, colour):
    # Tray 1 is PLA green with finish B: it fails any check that is on, so the pin must not apply.
    result = await _match_item(scheduler, [_slot(finish, colour)], [1])
    assert result.mapping == [0]


async def test_preview_ignores_a_pin_for_a_slot_with_a_check_on_like_the_scheduler(scheduler):
    slots = [_slot(False, True)]
    with patch.object(scheduler, "_job_slots", new=AsyncMock(return_value=slots)):
        preview = await scheduler.preview_match(
            MagicMock(), 3, archive_id=1, library_file_id=None, plate_id=None, slot_flags=[], pins={1: 1}
        )
    scheduled = await _match_item(scheduler, slots, [1])
    assert build(preview) == scheduled.mapping == [0]


@pytest.mark.parametrize("stored", [[1], [2], [0]])
async def test_preview_and_scheduler_agree_for_manual_slots(scheduler, stored):
    slots = [_slot(False, False)]
    with patch.object(scheduler, "_job_slots", new=AsyncMock(return_value=slots)):
        preview = await scheduler.preview_match(
            MagicMock(), 3, archive_id=1, library_file_id=None, plate_id=None, slot_flags=[], pins={1: stored[0]}
        )
    scheduled = await _match_item(scheduler, slots, stored)
    assert build(preview) == scheduled.mapping


def build(matches):
    from backend.app.services.filament_matcher import build_ams_mapping

    return build_ams_mapping(matches)


def test_duplicate_slot_ids_are_rejected():
    with pytest.raises(ValueError):
        match_slots([_slot(False, False), _slot(False, False)], TRAYS)


@pytest.mark.parametrize(
    "reason,survives",
    [
        (f"{MATERIAL_UNAVAILABLE_PREFIX} PLA", False),
        ("Waiting for the printer to finish drying", True),
        ("Nozzle not available: 0.6 mm", True),
        ("Waiting for filament", True),
    ],
)
async def test_hold_or_map_clears_only_its_own_reason(scheduler, reason, survives):
    item = _item(waiting_reason=reason)
    db = MagicMock(commit=AsyncMock())
    with patch.object(scheduler, "_match_item", new=AsyncMock(return_value=ItemMatch(mapping=[0]))):
        assert await scheduler._hold_or_map(db, item, 3) is True
    assert (item.waiting_reason == reason) is survives
    assert item.ams_mapping == "[0]"
