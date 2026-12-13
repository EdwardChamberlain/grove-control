"""Queue-stage nozzle hold (#436).

A pending job whose sliced nozzle diameter is not fitted (or parked in an H2C
rack) is held with "Nozzle not available: 0.4 mm" instead of failing at
dispatch. The hold clears when a matching nozzle is fitted, and unknown data
never holds a job.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.models.archive import PrintArchive
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.app.services.print_scheduler import PrintScheduler, _nozzle_hold_reason


def _status(*diameters: str, rack=None):
    return SimpleNamespace(
        nozzles=[SimpleNamespace(nozzle_diameter=d) for d in diameters],
        nozzle_rack=rack or [],
        raw_data={"ams": [], "vt_tray": []},
        state="IDLE",
    )


# ---------------------------------------------------------------------------
# _nozzle_hold_reason
# ---------------------------------------------------------------------------


def test_mismatch_holds_with_exact_message():
    assert _nozzle_hold_reason(0.4, _status("0.2")) == "Nozzle not available: 0.4 mm"


def test_matching_nozzle_passes():
    assert _nozzle_hold_reason(0.4, _status("0.4")) is None


def test_float_noise_matches_after_rounding():
    assert _nozzle_hold_reason(0.4, _status("0.40000001")) is None
    assert _nozzle_hold_reason(0.40000001, _status("0.4")) is None


def test_adjacent_size_does_not_match():
    assert _nozzle_hold_reason(0.4, _status("0.45")) == "Nozzle not available: 0.4 mm"
    assert _nozzle_hold_reason(0.45, _status("0.4")) == "Nozzle not available: 0.45 mm"


def test_dual_nozzle_either_passes():
    assert _nozzle_hold_reason(0.6, _status("0.4", "0.6")) is None
    assert _nozzle_hold_reason(0.8, _status("0.4", "0.6")) == "Nozzle not available: 0.8 mm"


def test_rack_nozzle_counts():
    status = _status("0.4", "0.4", rack=[{"id": 21, "diameter": "0.2"}])
    assert _nozzle_hold_reason(0.2, status) is None
    assert _nozzle_hold_reason(0.8, status) == "Nozzle not available: 0.8 mm"


@pytest.mark.parametrize("sliced", [None, 0, "", "abc"])
def test_unknown_sliced_diameter_passes(sliced):
    assert _nozzle_hold_reason(sliced, _status("0.4")) is None


@pytest.mark.parametrize("status", [None, SimpleNamespace(), _status(), _status("", "")])
def test_printer_without_reported_nozzles_passes(status):
    assert _nozzle_hold_reason(0.6, status) is None


# ---------------------------------------------------------------------------
# Queue pass: pinned printer
# ---------------------------------------------------------------------------


async def _seed_pinned(session_maker, sliced_nozzle, waiting_reason=None):
    async with session_maker() as db:
        db.add(
            Printer(id=3, name="Bench", serial_number="S3", ip_address="10.0.0.3", access_code="x", model="H2D"),
        )
        await db.flush()
        archive = PrintArchive(
            printer_id=3,
            filename="a.3mf",
            file_path="archives/a.3mf",
            file_size=1,
            nozzle_diameter=sliced_nozzle,
            status="completed",
        )
        db.add(archive)
        await db.flush()
        item = PrintQueueItem(
            printer_id=3,
            archive_id=archive.id,
            position=1,
            status="pending",
            force_color_match=False,
            waiting_reason=waiting_reason,
        )
        db.add(item)
        await db.commit()
        return item.id


async def _check_queue(session_maker, status):
    scheduler = PrintScheduler()

    async def bool_setting(_db, key, default=False):
        return default

    with (
        patch("backend.app.services.print_scheduler.async_session", session_maker),
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", return_value=True),
        patch("backend.app.services.print_scheduler.printer_manager.get_status", return_value=status),
        patch("backend.app.services.print_scheduler.ha_sensor_manager.blocked_printers", AsyncMock(return_value={})),
        patch.object(scheduler, "_get_bool_setting", side_effect=bool_setting),
        patch.object(scheduler, "_recover_stale_dispatches", AsyncMock()),
        patch.object(scheduler, "_check_heat_soaks", AsyncMock(return_value=set())),
        patch.object(scheduler, "_check_scheduled_dryings", AsyncMock()),
        patch.object(scheduler, "_check_auto_drying", AsyncMock()),
        patch.object(scheduler, "_is_printer_idle", return_value=False),
        patch.object(scheduler, "_launch_uploads", MagicMock()) as launched,
    ):
        await scheduler.check_queue()
        return launched


@pytest.mark.asyncio
async def test_queue_holds_job_and_clears_when_nozzle_fitted(test_engine):
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    item_id = await _seed_pinned(session_maker, 0.4)

    await _check_queue(session_maker, _status("0.2"))
    async with session_maker() as db:
        item = await db.get(PrintQueueItem, item_id)
    assert item.status == "pending"
    assert item.waiting_reason == "Nozzle not available: 0.4 mm"
    assert item.error_message is None

    # A matching nozzle is fitted: the hold clears (the printer is busy, so the
    # job then waits on the ordinary reservation reason instead).
    await _check_queue(session_maker, _status("0.4"))
    async with session_maker() as db:
        item = await db.get(PrintQueueItem, item_id)
    assert item.status == "pending"
    assert not (item.waiting_reason or "").startswith("Nozzle not available")


@pytest.mark.asyncio
async def test_queue_does_not_hold_on_unknown_data(test_engine):
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    no_diameter = await _seed_pinned(session_maker, None)
    await _check_queue(session_maker, _status("0.2"))
    async with session_maker() as db:
        assert not ((await db.get(PrintQueueItem, no_diameter)).waiting_reason or "").startswith("Nozzle")


@pytest.mark.asyncio
async def test_queue_clears_only_nozzle_reason(test_engine):
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    item_id = await _seed_pinned(session_maker, 0.4, waiting_reason="Waiting for filament: PLA")
    await _check_queue(session_maker, _status("0.4"))
    async with session_maker() as db:
        item = await db.get(PrintQueueItem, item_id)
    assert item.waiting_reason != "Nozzle not available: 0.4 mm"


# ---------------------------------------------------------------------------
# Model-wide printer selection
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_model_wide_selection_skips_printers_without_nozzle(db_session, printer_factory):
    wrong = await printer_factory(name="Wrong")
    right = await printer_factory(name="Right")
    statuses = {wrong.id: _status("0.2"), right.id: _status("0.4")}
    pm = MagicMock()
    pm.is_connected.return_value = True
    pm.get_status.side_effect = lambda pid: statuses[pid]
    pm.is_awaiting_plate_clear.return_value = False

    with patch("backend.app.services.print_scheduler.printer_manager", pm):
        scheduler = PrintScheduler()
        found = await scheduler._find_idle_printer_for_model(db_session, "X1C", set(), sliced_nozzle=0.4)
        assert found == (right.id, None)

        statuses[right.id] = _status("0.6")
        found = await scheduler._find_idle_printer_for_model(db_session, "X1C", set(), sliced_nozzle=0.4)
        assert found == (None, "Nozzle not available: 0.4 mm")

        # Without a sliced diameter nothing is filtered.
        found = await scheduler._find_idle_printer_for_model(db_session, "X1C", set())
        assert found[0] is not None
