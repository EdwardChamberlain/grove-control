"""Tests for the nozzle-diameter mismatch guard (#1899).

A file sliced for one nozzle size dispatched to a printer with a different
nozzle installed is rejected by the firmware with a cryptic HMS ("Failed to get
AMS mapping table" 0700_8012). The queue normally holds such a job; the dispatch
check is a backstop that returns the item to pending with the same hold message
instead of failing it. These cover the telemetry parsers and that backstop; the
decision itself is covered in test_filament_match_nozzle_fit.py.
"""

from contextlib import ExitStack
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
from backend.app.services.filament_match_service import (
    installed_nozzle_diameters,
    nozzle_hold_reason,
    rack_nozzle_diameters,
)
from backend.app.services.print_scheduler import PrintScheduler


def _state(*diameters: str):
    """PrinterState-shaped namespace with the given nozzle diameter strings."""
    return SimpleNamespace(nozzles=[SimpleNamespace(nozzle_diameter=d) for d in diameters])


def _h2c_state():
    """H2C telemetry with two mounted 0.4 hotends and rack stock."""
    return SimpleNamespace(
        nozzles=[SimpleNamespace(nozzle_diameter="0.4"), SimpleNamespace(nozzle_diameter="0.4")],
        nozzle_rack=[
            {"id": 0, "diameter": "0.4", "max_temp": 350, "serial_number": "SN-L"},
            # This entry retains a stale diameter after the hotend is parked.
            {"id": 1, "diameter": "0.4", "max_temp": 0, "serial_number": "N/A"},
            {"id": 16, "diameter": "0.4"},
            {"id": 18, "diameter": "0.6"},
            {"id": 21, "diameter": "0.2"},
        ],
    )


# ---------------------------------------------------------------------------
# installed_nozzle_diameters
# ---------------------------------------------------------------------------


def test_installed_parses_single_nozzle():
    assert installed_nozzle_diameters(_state("0.6")) == [0.6]


def test_installed_parses_dual_nozzle():
    assert installed_nozzle_diameters(_state("0.4", "0.6")) == [0.4, 0.6]


def test_installed_skips_empty_default_stub():
    # Single-nozzle printers still emit a 2-entry array; the second is an
    # empty-string default until MQTT fills it in.
    assert installed_nozzle_diameters(_state("0.4", "")) == [0.4]


def test_installed_skips_unparseable_and_zero():
    assert installed_nozzle_diameters(_state("", "abc", "0", "0.4")) == [0.4]


def test_installed_handles_no_status_or_no_nozzles():
    assert installed_nozzle_diameters(None) == []
    assert installed_nozzle_diameters(SimpleNamespace()) == []
    assert installed_nozzle_diameters(SimpleNamespace(nozzles=[])) == []


# ---------------------------------------------------------------------------
# H2C rack telemetry
# ---------------------------------------------------------------------------


def test_rack_nozzle_diameters_exclude_stale_and_unmounted_entries():
    status = _h2c_state()
    assert installed_nozzle_diameters(status) == [0.4]
    assert rack_nozzle_diameters(status) == [0.4, 0.6, 0.2]


def test_nozzle_rack_ignores_non_rack_and_unparseable_entries():
    status = SimpleNamespace(
        nozzle_rack=[
            {"id": 0, "diameter": "0.4"},
            {"id": 16, "diameter": ""},
            {"id": 17, "diameter": "abc"},
            {"id": 18, "nozzle_diameter": "0.6"},
            "not-a-dict",
        ]
    )
    assert rack_nozzle_diameters(status) == [0.6]


# ---------------------------------------------------------------------------
# End-to-end: the backstop fires inside _start_print BEFORE upload
# ---------------------------------------------------------------------------


@pytest.fixture
async def archive_case(tmp_path):
    """Build an archive-based queue item on a real in-memory DB + on-disk 3MF."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_maker = async_sessionmaker(engine, expire_on_commit=False)

    async def make_case(*, sliced_nozzle: float | None):
        base_dir = tmp_path / "case"
        base_dir.mkdir(exist_ok=True)
        archive_rel = Path("archives") / "job.3mf"
        archive_abs = base_dir / archive_rel
        archive_abs.parent.mkdir(parents=True, exist_ok=True)
        archive_abs.write_bytes(b"sliced 3mf")

        async with session_maker() as db:
            printer = Printer(
                name="H2S",
                serial_number="SN-H2S",
                ip_address="127.0.0.1",
                access_code="ac",
                model="H2S",
            )
            db.add(printer)
            await db.flush()
            archive = PrintArchive(
                printer_id=printer.id,
                filename="job.3mf",
                file_path=str(archive_rel),
                file_size=archive_abs.stat().st_size,
                nozzle_diameter=sliced_nozzle,
                status="completed",
            )
            db.add(archive)
            await db.flush()
            item = PrintQueueItem(
                printer_id=printer.id,
                archive_id=archive.id,
                status="pending",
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
                archive_abs=archive_abs,
                printer_id=printer.id,
                queue_item_id=item.id,
                start_print=MagicMock(return_value=True),
                upload=AsyncMock(return_value=True),
            )

    try:
        yield make_case
    finally:
        await engine.dispose()


def _assign_nozzle_only(current_status):
    """Dispatch's tray assignment with the material step stubbed out and the nozzle step real."""

    async def assign(_db, _printer_id, _slots, sliced_nozzle=None):
        return None, nozzle_hold_reason(sliced_nozzle, current_status())

    return assign


async def _run_start_print(ctx, *, installed_nozzles, nozzle_rack=None, after_upload_nozzles=None):
    scheduler = PrintScheduler()
    status = SimpleNamespace(
        nozzles=[SimpleNamespace(nozzle_diameter=d) for d in installed_nozzles],
        nozzle_rack=nozzle_rack or [],
    )
    holder = [status]
    delete_file = AsyncMock(return_value=True)
    if after_upload_nozzles is not None:
        # The nozzle is changed while the file is being transferred.
        async def swap_nozzle_during_upload(*_args, **_kwargs):
            holder[0] = SimpleNamespace(
                nozzles=[SimpleNamespace(nozzle_diameter=d) for d in after_upload_nozzles], nozzle_rack=[]
            )
            return True

        ctx.upload.side_effect = swap_nozzle_during_upload
    # The mismatch case returns before the upload path; the match case drives it
    # to start_print, so mirror the post-guard dependency patches the
    # cleanup-library harness uses (get_ftp_retry_settings et al. open their own
    # DB session, not our in-memory one, so they must be stubbed).
    patches = [
        patch.object(scheduler_module.settings, "base_dir", ctx.base_dir),
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
        patch(
            "backend.app.services.print_scheduler.printer_manager.get_status",
            MagicMock(side_effect=lambda _pid: holder[0]),
        ),
        patch("backend.app.services.print_scheduler.printer_manager.start_print", ctx.start_print),
        patch("backend.app.services.print_scheduler.printer_manager.set_awaiting_plate_clear", MagicMock()),
        patch("backend.app.services.print_scheduler.upload_file_async", ctx.upload),
        patch("backend.app.services.print_scheduler.delete_file_async", delete_file),
        patch("backend.app.services.print_scheduler.cache_3mf_download", MagicMock()),
        patch("backend.app.services.print_scheduler.spawn_background_task", MagicMock()),
        patch(
            "backend.app.services.print_scheduler.get_ftp_retry_settings", AsyncMock(return_value=(False, 0, 0, 1.0))
        ),
        patch("backend.app.services.notification_service.notification_service.on_queue_job_started", AsyncMock()),
        patch("backend.app.services.notification_service.notification_service.on_queue_job_failed", AsyncMock()),
        patch("backend.app.services.mqtt_relay.mqtt_relay.on_queue_job_started", AsyncMock()),
        patch.object(scheduler, "_propagate_owner_to_printer_manager", AsyncMock()),
        patch("backend.app.services.print_scheduler.assign_trays", _assign_nozzle_only(lambda: holder[0])),
        patch.object(scheduler, "_power_off_if_needed", AsyncMock()),
    ]
    with ExitStack() as stack:
        for p in patches:
            stack.enter_context(p)
        async with ctx.session_maker() as db:
            item = await db.get(PrintQueueItem, ctx.queue_item_id)
            await scheduler._start_print(db, item)
    return delete_file


@pytest.mark.asyncio
async def test_start_print_returns_to_pending_on_nozzle_mismatch_before_upload(archive_case):
    """0.6 slice on a 0.4-only printer: the item is held, not failed, and
    neither upload nor start_print is reached."""
    ctx = await archive_case(sliced_nozzle=0.6)
    await _run_start_print(ctx, installed_nozzles=["0.4"])

    async with ctx.session_maker() as db:
        item = await db.get(PrintQueueItem, ctx.queue_item_id)
    assert item.status == "pending"
    assert item.waiting_reason == "Nozzle not available: 0.6 mm"
    assert item.error_message is None
    ctx.upload.assert_not_called()
    ctx.start_print.assert_not_called()


@pytest.mark.asyncio
async def test_start_print_rechecks_the_nozzle_after_upload(archive_case):
    """The nozzle changes during the transfer: the item returns to pending held, the uploaded file
    is deleted and the print is not started."""
    ctx = await archive_case(sliced_nozzle=0.6)
    delete_file = await _run_start_print(ctx, installed_nozzles=["0.6"], after_upload_nozzles=["0.4"])

    async with ctx.session_maker() as db:
        item = await db.get(PrintQueueItem, ctx.queue_item_id)
    assert item.status == "pending"
    assert item.waiting_reason == "Nozzle not available: 0.6 mm"
    assert item.error_message is None
    ctx.upload.assert_called_once()
    delete_file.assert_called()
    ctx.start_print.assert_not_called()


@pytest.mark.asyncio
async def test_start_print_proceeds_when_nozzle_matches(archive_case):
    """0.6 slice on a 0.6 printer: the guard is a no-op and dispatch proceeds
    (item leaves 'pending', start_print is reached)."""
    ctx = await archive_case(sliced_nozzle=0.6)
    await _run_start_print(ctx, installed_nozzles=["0.6"])

    async with ctx.session_maker() as db:
        item = await db.get(PrintQueueItem, ctx.queue_item_id)
    assert item.status != "failed"
    ctx.start_print.assert_called_once()


@pytest.mark.asyncio
async def test_start_print_proceeds_when_matching_nozzle_is_in_rack(archive_case):
    """An H2C may fetch a matching nozzle from its tool-changer rack."""
    ctx = await archive_case(sliced_nozzle=0.2)
    await _run_start_print(ctx, installed_nozzles=["0.4", "0.4"], nozzle_rack=[{"id": 21, "diameter": "0.2"}])

    async with ctx.session_maker() as db:
        item = await db.get(PrintQueueItem, ctx.queue_item_id)
    assert item.status != "failed"
    ctx.start_print.assert_called_once()
