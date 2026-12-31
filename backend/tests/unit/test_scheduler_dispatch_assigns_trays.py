"""The queue decides compatibility, dispatch assigns the trays.

``_apply_fit`` (the queue pass) only sets or clears a material hold and never stores a tray
assignment. ``_start_print`` (dispatch) computes the AMS mapping from the live trays, and returns the
job to the queue, held and pending, when a slot has no tray any more.
"""

import json
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import backend.app.models  # noqa: F401 - populate Base.metadata
import backend.app.services.print_scheduler as scheduler_module
from backend.app.core.database import Base
from backend.app.models.archive import PrintArchive
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.app.services.print_scheduler import PrintScheduler

# --------------------------------------------------------------------------------------------
# Queue pass: _apply_fit
# --------------------------------------------------------------------------------------------


def _item(waiting_reason=None):
    return SimpleNamespace(id=1, waiting_reason=waiting_reason, ams_mapping=None, target_model=None)


@pytest.mark.parametrize(
    ("reason", "cleared"),
    [
        ("Material not available: PLA", True),
        ("Series not available: Bambu PLA Matte #FF0000", True),
        ("Series not available: Bambu PLA Matte; Material not available: PETG", True),
        ("Filament requirements unavailable", True),
        ("Waiting for AMS drying to complete", False),
        ("Nozzle not available: 0.6 mm", True),
        ("Waiting for printer reservation on P1", False),
        (None, True),
    ],
)
async def test_a_fit_clears_only_its_own_hold(reason, cleared):
    scheduler = PrintScheduler()
    item = _item(reason)
    db = SimpleNamespace(commit=AsyncMock())
    with (
        patch.object(scheduler, "_item_slots", new=AsyncMock(return_value=[])),
        patch("backend.app.services.print_scheduler.check_fit", new=AsyncMock(return_value=None)),
    ):
        assert await scheduler._apply_fit(db, item, 3) is True

    assert (item.waiting_reason is None) is cleared
    assert item.ams_mapping is None


async def test_a_misfit_sets_the_hold_and_stores_no_assignment():
    scheduler = PrintScheduler()
    item = _item("Material not available: old")
    db = SimpleNamespace(commit=AsyncMock())
    with (
        patch.object(scheduler, "_item_slots", new=AsyncMock(return_value=[])),
        patch(
            "backend.app.services.print_scheduler.check_fit",
            new=AsyncMock(return_value="Material not available: PETG"),
        ),
    ):
        assert await scheduler._apply_fit(db, item, 3) is False

    assert item.waiting_reason == "Material not available: PETG"
    assert item.ams_mapping is None
    db.commit.assert_awaited_once()


# --------------------------------------------------------------------------------------------
# Dispatch: _start_print
# --------------------------------------------------------------------------------------------


@pytest.fixture
async def dispatch_case(tmp_path):
    """A queue item on a real in-memory DB whose slots come from its per-slot settings."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_maker = async_sessionmaker(engine, expire_on_commit=False)

    async def make_case(overrides: list[dict]):
        base_dir = tmp_path / "case"
        base_dir.mkdir(exist_ok=True)
        archive_rel = Path("archives") / "job.3mf"
        archive_abs = base_dir / archive_rel
        archive_abs.parent.mkdir(parents=True, exist_ok=True)
        archive_abs.write_bytes(b"not a readable 3mf")  # so the per-slot settings describe the slots

        async with session_maker() as db:
            printer = Printer(name="X1C", serial_number="SN-X1C", ip_address="127.0.0.1", access_code="ac", model="X1C")
            db.add(printer)
            await db.flush()
            archive = PrintArchive(
                printer_id=printer.id,
                filename="job.3mf",
                file_path=str(archive_rel),
                file_size=archive_abs.stat().st_size,
                status="completed",
            )
            db.add(archive)
            await db.flush()
            item = PrintQueueItem(
                printer_id=printer.id,
                archive_id=archive.id,
                status="pending",
                filament_overrides=json.dumps(overrides),
                bed_levelling="on",
                flow_cali="off",
                vibration_cali=True,
                layer_inspect=False,
                timelapse=False,
                use_ams=True,
                nozzle_offset_cali="on",
            )
            db.add(item)
            await db.commit()
            return SimpleNamespace(
                session_maker=session_maker,
                base_dir=base_dir,
                queue_item_id=item.id,
                start_print=MagicMock(return_value=True),
                upload=AsyncMock(return_value=True),
            )

    try:
        yield make_case
    finally:
        await engine.dispose()


def _status(*trays):
    return SimpleNamespace(
        raw_data={"ams": [{"id": 0, "tray": list(trays)}], "vt_tray": []},
        nozzles=[],
        nozzle_rack=[],
        ams_filament_backup=None,
        fila_switch=None,
    )


def _tray(tray_id, tray_type="PLA", color="FF0000FF"):
    return {"id": tray_id, "tray_type": tray_type, "tray_color": color, "tray_info_idx": ""}


async def _run_start_print(ctx, status, *, claimed=False, extra_patches=(), **start_kwargs):
    """Run ``_start_print`` once and return the stored row.

    ``claimed`` sets ``dispatching_at`` first, as the scheduler's dispatch claim does for every real queue
    print, so ``_start_print`` takes the compare-and-set path instead of the no-claim shortcut.
    """
    if claimed:
        async with ctx.session_maker() as db:
            row = await db.get(PrintQueueItem, ctx.queue_item_id)
            row.dispatching_at = datetime.now(timezone.utc)
            await db.commit()
    scheduler = PrintScheduler()
    patches = [
        patch.object(scheduler_module.settings, "base_dir", ctx.base_dir),
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
        patch("backend.app.services.print_scheduler.printer_manager.get_status", MagicMock(return_value=status)),
        patch("backend.app.services.print_scheduler.printer_manager.start_print", ctx.start_print),
        patch("backend.app.services.print_scheduler.printer_manager.set_awaiting_plate_clear", MagicMock()),
        patch("backend.app.services.print_scheduler.upload_file_async", ctx.upload),
        patch("backend.app.services.print_scheduler.delete_file_async", AsyncMock(return_value=True)),
        patch("backend.app.services.print_scheduler.cache_3mf_download", MagicMock()),
        patch("backend.app.services.print_scheduler.spawn_background_task", MagicMock()),
        patch(
            "backend.app.services.print_scheduler.get_ftp_retry_settings", AsyncMock(return_value=(False, 0, 0, 1.0))
        ),
        patch("backend.app.services.notification_service.notification_service.on_queue_job_started", AsyncMock()),
        patch("backend.app.services.notification_service.notification_service.on_queue_job_failed", AsyncMock()),
        patch("backend.app.services.mqtt_relay.mqtt_relay.on_queue_job_started", AsyncMock()),
        patch.object(scheduler, "_propagate_owner_to_printer_manager", AsyncMock()),
        patch.object(scheduler, "_power_off_if_needed", AsyncMock()),
        *extra_patches,
    ]
    with ExitStack() as stack:
        for p in patches:
            stack.enter_context(p)
        async with ctx.session_maker() as db:
            item = await db.get(PrintQueueItem, ctx.queue_item_id)
            await scheduler._start_print(db, item, **start_kwargs)
    async with ctx.session_maker() as db:
        return await db.get(PrintQueueItem, ctx.queue_item_id)


RED_PLA = {
    "slot_id": 1,
    "type": "PLA",
    "color": "#FF0000",
    "force_color_match": True,
    "force_series_match": False,
}


async def test_dispatch_assigns_the_trays_from_the_live_status(dispatch_case):
    ctx = await dispatch_case([RED_PLA])

    item = await _run_start_print(ctx, _status(_tray(0, color="00FF00FF"), _tray(1)))

    ctx.start_print.assert_called_once()
    assert ctx.start_print.call_args.kwargs["ams_mapping"] == [1]
    assert not hasattr(item, "ams_mapping"), "the retired job-level column stays gone"
    # The mapping dispatch assigned is stored with the claim, for usage attribution after a restart.
    assert json.loads(item.dispatched_ams_mapping) == [1]


async def test_a_claimed_dispatch_stores_the_mapping_in_the_compare_and_set(dispatch_case):
    """Real queue prints carry ``dispatching_at``, so they claim the row with the CAS update, not the shortcut."""
    ctx = await dispatch_case([RED_PLA])

    item = await _run_start_print(ctx, _status(_tray(0, color="00FF00FF"), _tray(1)), claimed=True)

    ctx.start_print.assert_called_once()
    assert item.status == "dispatching"
    assert item.dispatching_at is not None, "the claim path, not the no-claim shortcut, was exercised"
    assert item.dispatch_subtask_id
    assert json.loads(item.dispatched_ams_mapping) == [1]


async def test_releasing_the_reservation_for_drying_clears_the_stored_mapping(dispatch_case):
    """Drying found at the command boundary returns the job to pending; the mapping it stored goes too."""
    ctx = await dispatch_case([RED_PLA])
    async with ctx.session_maker() as db:
        row = await db.get(PrintQueueItem, ctx.queue_item_id)
        row.wait_for_drying_complete = True  # so no stop command is needed
        await db.commit()
    # The first read (the gate before the reservation) is clear; the second (the command boundary) is drying.
    drying_reads = patch.object(PrintScheduler, "_active_drying_ams_ids", side_effect=[(), (0,)])

    with patch("backend.app.main.unregister_expected_print"):
        item = await _run_start_print(
            ctx, _status(_tray(0, color="00FF00FF"), _tray(1)), claimed=True, extra_patches=[drying_reads]
        )

    ctx.start_print.assert_not_called()
    assert item.status == "pending"
    assert item.waiting_reason == "Waiting for AMS drying to complete"
    assert item.dispatch_subtask_id is None
    assert item.dispatched_ams_mapping is None


async def test_a_held_dispatch_stores_no_mapping(dispatch_case):
    ctx = await dispatch_case([RED_PLA])

    item = await _run_start_print(ctx, _status(_tray(0, color="00FF00FF")))

    assert item.status == "pending"
    assert item.dispatched_ams_mapping is None


@pytest.mark.parametrize("claimed", [False, True])
async def test_a_failed_print_command_clears_the_stored_mapping(dispatch_case, claimed):
    ctx = await dispatch_case([RED_PLA])
    ctx.start_print.return_value = False

    item = await _run_start_print(ctx, _status(_tray(0, color="00FF00FF"), _tray(1)), claimed=claimed)

    assert item.status == "failed"
    assert item.dispatched_ams_mapping is None


async def test_dispatch_honours_a_pinned_tray(dispatch_case):
    ctx = await dispatch_case([{**RED_PLA, "pinned_tray_id": 0}])

    await _run_start_print(ctx, _status(_tray(0, color="00FF00FF"), _tray(1)))

    assert ctx.start_print.call_args.kwargs["ams_mapping"] == [0]


@pytest.mark.parametrize("pin", [None, 3])
async def test_a_slot_with_no_tray_returns_the_job_to_the_queue_held(dispatch_case, pin):
    """The spool was swapped after the queue checked: not a failed print, just held again."""
    overrides = [{**RED_PLA, "pinned_tray_id": pin}] if pin is not None else [RED_PLA]
    ctx = await dispatch_case(overrides)

    item = await _run_start_print(ctx, _status(_tray(0, color="00FF00FF")))

    assert item.status == "pending"
    assert item.waiting_reason == "Material not available: PLA #FF0000"
    assert item.error_message is None
    assert item.manual_start is False
    assert item.completed_at is None
    ctx.upload.assert_not_called()
    ctx.start_print.assert_not_called()


async def test_a_job_with_no_filament_information_is_deferred_not_dispatched(dispatch_case):
    """A file that declares no filament and has no per-slot settings: held, never printed unverified."""
    ctx = await dispatch_case([])

    item = await _run_start_print(ctx, _status(_tray(0)))

    assert item.status == "pending"
    assert item.waiting_reason == "Filament requirements unavailable: no filament information in file"
    assert item.error_message is None
    assert item.manual_start is False
    ctx.upload.assert_not_called()
    ctx.start_print.assert_not_called()


async def test_a_job_whose_file_is_missing_is_deferred_not_dispatched(dispatch_case):
    ctx = await dispatch_case([])
    (ctx.base_dir / "archives" / "job.3mf").unlink()

    item = await _run_start_print(ctx, _status(_tray(0)))

    assert item.status == "pending"
    assert item.waiting_reason == "Filament requirements unavailable"
    assert item.error_message is None
    assert item.manual_start is False
    ctx.upload.assert_not_called()
    ctx.start_print.assert_not_called()


async def test_missing_printer_status_defers_dispatch_with_a_plain_hold(dispatch_case):
    ctx = await dispatch_case([RED_PLA])

    item = await _run_start_print(ctx, None)

    assert item.status == "pending"
    assert item.waiting_reason == "Printer status unavailable"
    assert item.error_message is None
    assert item.manual_start is False
    ctx.upload.assert_not_called()
    ctx.start_print.assert_not_called()


async def test_a_heat_soak_dispatch_that_no_longer_fits_stays_held_without_a_retry_block(dispatch_case):
    ctx = await dispatch_case([RED_PLA])
    async with ctx.session_maker() as db:
        row = await db.get(PrintQueueItem, ctx.queue_item_id)
        row.status = "dispatching"
        await db.commit()

    item = await _run_start_print(ctx, _status(_tray(0, color="00FF00FF")), heat_soak_complete=True)

    assert item.waiting_reason == "Material not available: PLA #FF0000"
    assert item.manual_start is False
    assert item.error_message is None
    ctx.start_print.assert_not_called()
