"""Per-slot match flags and the fit check for queue items assigned to a specific printer."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app.services.filament_match_service import (
    REQUIREMENTS_UNAVAILABLE,
    check_fit as real_check_fit,
    parse_filament_overrides,
)
from backend.app.services.filament_matcher import JobSlot, match_slots
from backend.app.services.print_scheduler import PrintScheduler

SLOT = JobSlot(slot_id=1, type="PLA", match_finish=False, match_colour=False)


def _queue_item():
    return SimpleNamespace(
        id=17,
        printer_id=3,
        target_model=None,
        target_location=None,
        archive_id=11,
        library_file_id=None,
        plate_id=None,
        archive=None,
        library_file=None,
        printer=None,
        scheduled_time=None,
        manual_start=False,
        require_previous_success=False,
        ams_mapping=None,
        filament_overrides='[{"slot_id": 1, "type": "PLA", "color": "#FF0000", "color_name": "Red"}]',
        waiting_reason=None,
        print_time_seconds=None,
    )


def _queue_results(item):
    items_result = MagicMock()
    items_result.scalars.return_value.all.return_value = [item]
    busy_result = MagicMock()
    busy_result.all.return_value = []
    return items_result, busy_result


@pytest.fixture
def scheduler():
    return PrintScheduler()


@pytest.fixture(autouse=True)
def skip_dispatch_recovery():
    """These queue-selection tests provide only pending-item query fixtures."""
    with (
        patch.object(PrintScheduler, "_recover_stale_dispatches", new=AsyncMock()),
        patch.object(PrintScheduler, "_check_heat_soaks", new=AsyncMock(return_value=set())),
    ):
        yield


def test_colour_check_never_falls_back_across_nozzles():
    slot = JobSlot(slot_id=1, type="PLA", color="#FF0000", nozzle_id=1, match_finish=False)
    loaded = [
        {"global_tray_id": 0, "type": "PLA", "color": "#FF0000", "tray_info_idx": "", "extruder_id": 0},
        {"global_tray_id": 4, "type": "PLA", "color": "#0000FF", "tray_info_idx": "", "extruder_id": 1},
    ]

    assert match_slots([slot], loaded)[0].tray is None


def test_material_variants_of_one_family_match():
    slot = JobSlot(slot_id=1, type="PAHT-CF", color="#000000", match_finish=False)
    loaded = [{"global_tray_id": 0, "type": "PA12-CF", "color": "#000000", "tray_info_idx": ""}]

    assert match_slots([slot], loaded)[0].tray["global_tray_id"] == 0


def test_unforced_slot_never_crosses_material_family():
    slot = JobSlot(
        slot_id=1, type="PLA", tray_info_idx="shared", color="#FF0000", match_finish=False, match_colour=False
    )
    loaded = [{"global_tray_id": 0, "type": "ABS", "color": "#FF0000", "tray_info_idx": "shared"}]

    assert match_slots([slot], loaded)[0].tray is None


def test_missing_per_slot_flag_means_both_checks_on():
    assert parse_filament_overrides('[{"slot_id": 1, "type": "PLA", "color": "#FF0000"}]') == [
        {
            "slot_id": 1,
            "type": "PLA",
            "color": "#FF0000",
            "force_color_match": True,
            "force_finish_match": True,
            "pinned_tray_id": None,
        }
    ]


@pytest.mark.parametrize("invalid_value", [None, 0, 1, "false", "true", ""])
def test_malformed_persisted_slot_flag_means_on(invalid_value):
    raw = f'[{{"slot_id": 1, "type": "PLA", "color": "#FF0000", "force_color_match": {json.dumps(invalid_value)}}}]'

    (override,) = parse_filament_overrides(raw)

    assert (override["force_color_match"], override["force_finish_match"]) == (True, True)


def test_flags_are_independent_and_not_derived_from_each_other():
    """Turning colour off does not turn finish off: each flag is its own, and on when missing."""
    flags = [
        (o["force_color_match"], o["force_finish_match"])
        for o in parse_filament_overrides(
            '[{"slot_id": 1, "force_color_match": false},'
            ' {"slot_id": 2, "force_color_match": true, "force_finish_match": false},'
            ' {"slot_id": 3, "force_color_match": true, "force_finish_match": "no"},'
            ' {"slot_id": 4}]'
        )
    ]

    assert flags == [(False, True), (True, False), (True, True), (True, True)]


async def test_model_job_with_checks_off_accepts_same_material_in_any_colour(scheduler):
    printer = SimpleNamespace(id=3, name="P1S")
    result = MagicMock()
    result.scalars.return_value.all.return_value = [printer]
    db = AsyncMock()
    db.execute = AsyncMock(return_value=result)
    status = SimpleNamespace(
        raw_data={"ams": [{"id": 0, "tray": [{"id": 0, "tray_type": "PLA", "tray_color": "0000FFFF"}]}]},
        fila_switch=None,
    )
    slot = JobSlot(slot_id=1, type="PLA", color="#FFFFFF", match_finish=False, match_colour=False)

    with (
        patch("backend.app.services.print_scheduler.printer_manager") as mock_pm,
        patch("backend.app.services.filament_match_service.printer_manager", mock_pm),
        patch.object(scheduler, "_is_printer_idle", return_value=True),
    ):
        mock_pm.is_connected.return_value = True
        mock_pm.get_status.return_value = status
        printer_id, waiting_reason = await scheduler._find_idle_printer_for_model(db, "P1S", set(), job_slots=[slot])

    assert printer_id == 3
    assert waiting_reason is None


async def _check_queue(scheduler, item, *, fit_reason=None, slots=(SLOT,), real_fit=False):
    items_result, busy_result = _queue_results(item)
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[items_result, busy_result])
    db.get = AsyncMock(return_value=item)
    with (
        patch("backend.app.services.print_scheduler.async_session") as session_ctx,
        patch("backend.app.services.print_scheduler.printer_manager") as mock_pm,
        patch.object(scheduler, "_get_bool_setting", new=AsyncMock(return_value=False)),
        patch.object(scheduler, "_is_printer_idle", return_value=True),
        patch(
            "backend.app.services.print_scheduler.check_fit",
            new=real_check_fit if real_fit else AsyncMock(return_value=fit_reason),
        ) as check_fit,
        patch("backend.app.services.print_scheduler.job_slots", new=AsyncMock(return_value=list(slots))),
        patch.object(scheduler, "_find_idle_printer_for_model", new=AsyncMock(return_value=(3, None))),
        patch.object(scheduler, "_get_job_name", new=AsyncMock(return_value="Benchy")),
        patch.object(scheduler, "_get_printer", new=AsyncMock(return_value=SimpleNamespace(id=3, name="P1S"))),
        patch.object(scheduler, "_block_on_filament_deficit", new=AsyncMock(return_value=False)),
        patch.object(scheduler, "_claim_for_dispatch", new=AsyncMock(return_value=True)),
        patch.object(scheduler, "_clear_dispatch_claim", new=AsyncMock()),
        patch.object(scheduler, "_start_print", new=AsyncMock()) as start_print,
        patch.object(scheduler, "_check_auto_drying", new=AsyncMock()),
        patch("backend.app.services.print_scheduler.notification_service.on_queue_job_assigned", new=AsyncMock()),
        patch("backend.app.services.print_scheduler.notification_service.on_queue_job_waiting", new=AsyncMock()),
    ):
        mock_pm.is_connected.return_value = True
        session_ctx.return_value.__aenter__ = AsyncMock(return_value=db)
        session_ctx.return_value.__aexit__ = AsyncMock(return_value=False)
        await scheduler.check_queue()
    return db, check_fit, start_print


async def test_model_job_is_fit_checked_on_the_chosen_printer_and_stores_no_mapping(scheduler):
    item = _queue_item()
    item.printer_id = None
    item.target_model = "P1S"

    db, check_fit, start_print = await _check_queue(scheduler, item)

    check_fit.assert_awaited_once_with(db, 3, [SLOT], None)
    assert item.ams_mapping is None, "dispatch assigns the trays, the queue never stores them"
    start_print.assert_awaited_once_with(db, item)


async def test_assigned_job_with_unreadable_requirements_is_held_not_dispatched(scheduler):
    """No readable 3MF and no stored per-slot settings: the job cannot be verified, so it waits."""
    item = _queue_item()
    item.filament_overrides = None

    _, _, start_print = await _check_queue(scheduler, item, slots=[], real_fit=True)

    start_print.assert_not_awaited()
    assert item.waiting_reason == REQUIREMENTS_UNAVAILABLE
    assert item.ams_mapping is None


async def test_the_requirements_hold_clears_once_the_slots_can_be_read(scheduler):
    item = _queue_item()
    item.waiting_reason = REQUIREMENTS_UNAVAILABLE

    db, _, start_print = await _check_queue(scheduler, item, real_fit=True)

    start_print.assert_awaited_once_with(db, item)
    assert item.waiting_reason is None


async def test_model_job_with_unreadable_requirements_is_held_not_assigned(scheduler):
    item = _queue_item()
    item.printer_id = None
    item.target_model = "P1S"
    item.library_file_id = 7
    item.archive_id = None

    _, _, start_print = await _check_queue(scheduler, item, slots=[])

    start_print.assert_not_awaited()
    assert item.printer_id is None
    assert item.waiting_reason == REQUIREMENTS_UNAVAILABLE


async def test_assigned_job_waits_when_a_slot_has_no_tray(scheduler):
    item = _queue_item()

    _, _, start_print = await _check_queue(scheduler, item, fit_reason="Material not available: PLA #FF0000")

    start_print.assert_not_awaited()
    assert item.waiting_reason == "Material not available: PLA #FF0000"
    assert item.ams_mapping is None


async def test_assigned_job_clears_its_hold_and_starts_once_a_tray_fits(scheduler):
    item = _queue_item()
    item.waiting_reason = "Material not available: PLA #FF0000"

    db, _, start_print = await _check_queue(scheduler, item)

    start_print.assert_awaited_once_with(db, item)
    assert item.waiting_reason is None
    assert item.ams_mapping is None
