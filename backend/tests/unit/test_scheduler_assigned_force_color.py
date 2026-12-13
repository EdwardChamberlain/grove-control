"""Force-colour enforcement for queue items assigned to a specific printer."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app.services.filament_matcher import JobSlot, match_slots
from backend.app.services.print_scheduler import ItemMatch, PrintScheduler


def _queue_item(*, force_color_match: bool = True):
    return SimpleNamespace(
        id=17,
        printer_id=3,
        target_model=None,
        target_location=None,
        required_filament_types='["PLA"]',
        archive_id=11,
        library_file_id=None,
        plate_id=None,
        archive=None,
        library_file=None,
        printer=None,
        scheduled_time=None,
        manual_start=False,
        force_color_match=force_color_match,
        require_previous_success=False,
        ams_mapping=None,
        filament_overrides=(
            '[{"slot_id": 1, "type": "PLA", "color": "#FF0000", '
            f'"color_name": "Red", "force_color_match": {str(force_color_match).lower()}}}]'
        ),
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


def test_missing_per_slot_flag_inherits_safe_queue_default(scheduler):
    item = _queue_item()
    item.filament_overrides = '[{"slot_id": 1, "type": "PLA", "color": "#FF0000"}]'

    assert scheduler._get_force_color_overrides(item) == [
        {"slot_id": 1, "type": "PLA", "color": "#FF0000", "force_color_match": True, "force_finish_match": True}
    ]


@pytest.mark.parametrize("invalid_value", [None, 0, 1, "false", "true", ""])
def test_malformed_persisted_slot_flag_inherits_safe_queue_default(scheduler, invalid_value):
    item = _queue_item()
    item.filament_overrides = (
        f'[{{"slot_id": 1, "type": "PLA", "color": "#FF0000", "force_color_match": {json.dumps(invalid_value)}}}]'
    )

    assert scheduler._get_force_color_overrides(item) == [
        {"slot_id": 1, "type": "PLA", "color": "#FF0000", "force_color_match": True, "force_finish_match": True}
    ]


def test_old_row_without_finish_flag_takes_the_slots_colour_flag(scheduler):
    """Rows written before the finish flag existed keep the colour state they had."""
    item = _queue_item()
    item.filament_overrides = (
        '[{"slot_id": 1, "type": "PLA", "color": "#FF0000", "force_color_match": false},'
        ' {"slot_id": 2, "type": "PLA", "color": "#00FF00", "force_color_match": true},'
        ' {"slot_id": 3, "type": "PLA", "color": "#0000FF"}]'
    )
    item.force_color_match = False

    flags = [(o["force_color_match"], o["force_finish_match"]) for o in scheduler._get_filament_overrides(item)]

    # Slot 3 has no flags of its own, so it takes the queue-level one (off).
    assert flags == [(False, False), (True, True), (False, False)]


def test_explicit_finish_flag_is_read_and_a_malformed_one_follows_colour(scheduler):
    item = _queue_item()
    item.filament_overrides = (
        '[{"slot_id": 1, "type": "PLA", "color": "#FF0000", "force_color_match": true, "force_finish_match": false},'
        ' {"slot_id": 2, "type": "PLA", "color": "#00FF00", "force_color_match": true, "force_finish_match": "no"}]'
    )

    flags = [(o["force_color_match"], o["force_finish_match"]) for o in scheduler._get_filament_overrides(item)]

    assert flags == [(True, False), (True, True)]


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
        patch.object(scheduler, "_is_printer_idle", return_value=True),
    ):
        mock_pm.is_connected.return_value = True
        mock_pm.get_status.return_value = status
        printer_id, waiting_reason = await scheduler._find_idle_printer_for_model(db, "P1S", set(), job_slots=[slot])

    assert printer_id == 3
    assert waiting_reason is None


async def _check_queue(scheduler, item, match):
    items_result, busy_result = _queue_results(item)
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[items_result, busy_result])
    db.get = AsyncMock(return_value=item)
    with (
        patch("backend.app.services.print_scheduler.async_session") as session_ctx,
        patch("backend.app.services.print_scheduler.printer_manager") as mock_pm,
        patch.object(scheduler, "_get_bool_setting", new=AsyncMock(return_value=False)),
        patch.object(scheduler, "_is_printer_idle", return_value=True),
        patch.object(scheduler, "_match_item", new=AsyncMock(return_value=match)) as match_item,
        patch.object(scheduler, "_job_slots", new=AsyncMock(return_value=[])),
        patch.object(scheduler, "_find_idle_printer_for_model", new=AsyncMock(return_value=(3, None))),
        patch.object(scheduler, "_get_job_name", new=AsyncMock(return_value="Benchy")),
        patch.object(scheduler, "_get_printer", new=AsyncMock(return_value=SimpleNamespace(id=3, name="P1S"))),
        patch.object(scheduler, "_block_on_filament_deficit", new=AsyncMock(return_value=False)),
        patch.object(scheduler, "_claim_for_dispatch", new=AsyncMock(return_value=True)),
        patch.object(scheduler, "_clear_dispatch_claim", new=AsyncMock()),
        patch.object(scheduler, "_start_print", new=AsyncMock()) as start_print,
        patch.object(scheduler, "_check_auto_drying", new=AsyncMock()),
        patch("backend.app.services.print_scheduler.notification_service.on_queue_job_assigned", new=AsyncMock()),
    ):
        mock_pm.is_connected.return_value = True
        session_ctx.return_value.__aenter__ = AsyncMock(return_value=db)
        session_ctx.return_value.__aexit__ = AsyncMock(return_value=False)
        await scheduler.check_queue()
    return db, match_item, start_print


async def test_model_job_takes_its_mapping_from_the_matcher_on_the_chosen_printer(scheduler):
    item = _queue_item(force_color_match=False)
    item.printer_id = None
    item.target_model = "P1S"
    item.ams_mapping = "[2]"

    db, match_item, start_print = await _check_queue(scheduler, item, ItemMatch(mapping=[0]))

    match_item.assert_awaited_once_with(db, 3, item)
    assert item.ams_mapping == "[0]"
    start_print.assert_awaited_once_with(db, item)


@pytest.mark.asyncio
@patch("backend.app.services.print_scheduler.printer_manager")
async def test_forced_job_waits_when_material_metadata_is_missing(mock_pm, scheduler):
    item = _queue_item()
    item.filament_overrides = None
    items_result, busy_result = _queue_results(item)
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[items_result, busy_result])
    db.get = AsyncMock(return_value=item)
    mock_pm.is_connected.return_value = True

    with (
        patch("backend.app.services.print_scheduler.async_session") as session_ctx,
        patch.object(scheduler, "_get_bool_setting", new=AsyncMock(return_value=False)),
        patch.object(scheduler, "_start_print", new=AsyncMock()) as start_print,
        patch.object(scheduler, "_check_auto_drying", new=AsyncMock()),
    ):
        session_ctx.return_value.__aenter__ = AsyncMock(return_value=db)
        session_ctx.return_value.__aexit__ = AsyncMock(return_value=False)
        await scheduler.check_queue()

    start_print.assert_not_awaited()
    assert item.waiting_reason == "Material/colour metadata unavailable; cannot verify a safe filament match"
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
@patch("backend.app.services.print_scheduler.printer_manager")
async def test_unforced_job_waits_when_material_metadata_is_missing(mock_pm, scheduler):
    item = _queue_item(force_color_match=False)
    item.filament_overrides = None
    items_result, busy_result = _queue_results(item)
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[items_result, busy_result])
    mock_pm.is_connected.return_value = True

    with (
        patch("backend.app.services.print_scheduler.async_session") as session_ctx,
        patch.object(scheduler, "_get_bool_setting", new=AsyncMock(return_value=False)),
        patch.object(scheduler, "_start_print", new=AsyncMock()) as start_print,
        patch.object(scheduler, "_check_auto_drying", new=AsyncMock()),
    ):
        session_ctx.return_value.__aenter__ = AsyncMock(return_value=db)
        session_ctx.return_value.__aexit__ = AsyncMock(return_value=False)
        await scheduler.check_queue()

    start_print.assert_not_awaited()
    assert item.waiting_reason == "Material/colour metadata unavailable; cannot verify a safe filament match"


@pytest.mark.asyncio
@patch("backend.app.services.print_scheduler.printer_manager")
async def test_forced_job_waits_when_material_metadata_is_malformed(mock_pm, scheduler):
    item = _queue_item()
    item.filament_overrides = "not-json"
    items_result, busy_result = _queue_results(item)
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[items_result, busy_result])
    mock_pm.is_connected.return_value = True

    with (
        patch("backend.app.services.print_scheduler.async_session") as session_ctx,
        patch.object(scheduler, "_get_bool_setting", new=AsyncMock(return_value=False)),
        patch.object(scheduler, "_start_print", new=AsyncMock()) as start_print,
        patch.object(scheduler, "_check_auto_drying", new=AsyncMock()),
    ):
        session_ctx.return_value.__aenter__ = AsyncMock(return_value=db)
        session_ctx.return_value.__aexit__ = AsyncMock(return_value=False)
        await scheduler.check_queue()

    start_print.assert_not_awaited()
    assert item.waiting_reason == "Material/colour metadata unavailable; cannot verify a safe filament match"


async def test_assigned_job_waits_when_a_slot_has_no_tray(scheduler):
    item = _queue_item()
    match = ItemMatch(mapping=[-1], reason="Material not available: PLA #FF0000")

    _, _, start_print = await _check_queue(scheduler, item, match)

    start_print.assert_not_awaited()
    assert item.waiting_reason == "Material not available: PLA #FF0000"


async def test_assigned_job_clears_its_hold_and_starts_once_a_tray_matches(scheduler):
    item = _queue_item()
    item.waiting_reason = "Material not available: PLA #FF0000"
    item.ams_mapping = "[0]"  # stale mapping to a different-colour tray

    db, _, start_print = await _check_queue(scheduler, item, ItemMatch(mapping=[2]))

    start_print.assert_awaited_once_with(db, item)
    assert item.ams_mapping == "[2]"
    assert item.waiting_reason is None
