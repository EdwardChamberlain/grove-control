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
from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.app.services.print_scheduler import (
    PrintScheduler,
    _candidates_for,
    _defer_incompatible_dispatch,
    _nozzle_hold_reason,
)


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


def test_h2c_rack_fixture_counts():
    from tests.unit.test_scheduler_nozzle_mismatch import _h2c_state

    assert _nozzle_hold_reason(0.6, _h2c_state()) is None
    assert _nozzle_hold_reason(0.8, _h2c_state()) == "Nozzle not available: 0.8 mm"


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
# Queue pass
# ---------------------------------------------------------------------------


async def _seed(session_maker, sliced_nozzle, *, waiting_reason=None, target_model=None, pinned=True):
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
            printer_id=3 if pinned else None,
            target_model=target_model,
            archive_id=archive.id,
            position=1,
            status="pending",
            force_color_match=False,
            waiting_reason=waiting_reason,
        )
        db.add(item)
        await db.commit()
        return item.id


async def _check_queue(session_maker, status, *, idle=True):
    scheduler = PrintScheduler()

    async def bool_setting(_db, key, default=False):
        return default

    with (
        patch("backend.app.services.print_scheduler.async_session", session_maker),
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", return_value=True),
        patch("backend.app.services.print_scheduler.printer_manager.get_status", return_value=status),
        patch("backend.app.services.print_scheduler.ha_sensor_manager.blocked_printers", AsyncMock(return_value={})),
        patch("backend.app.services.print_scheduler.notification_service.on_queue_job_waiting", AsyncMock()),
        patch("backend.app.services.print_scheduler.notification_service.on_queue_job_assigned", AsyncMock()),
        patch.object(scheduler, "_get_bool_setting", side_effect=bool_setting),
        patch.object(scheduler, "_recover_stale_dispatches", AsyncMock()),
        patch.object(scheduler, "_check_heat_soaks", AsyncMock(return_value=set())),
        patch.object(scheduler, "_check_scheduled_dryings", AsyncMock()),
        patch.object(scheduler, "_check_auto_drying", AsyncMock()),
        patch.object(scheduler, "_is_printer_idle", return_value=idle),
        patch.object(scheduler, "_launch_uploads", MagicMock()) as launched,
    ):
        await scheduler.check_queue()
        return launched


async def _load(session_maker, item_id):
    async with session_maker() as db:
        return await db.get(PrintQueueItem, item_id)


@pytest.mark.asyncio
async def test_queue_holds_job_and_clears_when_nozzle_fitted(test_engine):
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    item_id = await _seed(session_maker, 0.4)

    launched = await _check_queue(session_maker, _status("0.2"))
    item = await _load(session_maker, item_id)
    assert item.status == "pending"
    assert item.waiting_reason == "Nozzle not available: 0.4 mm"
    assert item.error_message is None
    launched.assert_not_called()

    # The printer is idle, so nothing else overwrites the reason: it must be
    # the nozzle clear that removes it, and the job then dispatches.
    launched = await _check_queue(session_maker, _status("0.4"))
    item = await _load(session_maker, item_id)
    assert item.waiting_reason is None
    launched.assert_called_once()


@pytest.mark.asyncio
async def test_queue_clears_only_the_nozzle_reason(test_engine):
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    item_id = await _seed(session_maker, 0.4, waiting_reason="Waiting for filament: PLA")
    await _check_queue(session_maker, _status("0.4"))
    assert (await _load(session_maker, item_id)).waiting_reason == "Waiting for filament: PLA"


@pytest.mark.asyncio
async def test_queue_nozzle_hold_replaces_stale_reason(test_engine):
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    item_id = await _seed(session_maker, 0.4, waiting_reason="Waiting for printer reservation on Bench")
    await _check_queue(session_maker, _status("0.2"), idle=False)
    assert (await _load(session_maker, item_id)).waiting_reason == "Nozzle not available: 0.4 mm"


@pytest.mark.asyncio
@pytest.mark.parametrize("sliced,status", [(None, _status("0.2")), (0.4, None), (0.4, _status())])
async def test_queue_does_not_hold_on_unknown_data(test_engine, sliced, status):
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    item_id = await _seed(session_maker, sliced)
    launched = await _check_queue(session_maker, status)
    assert (await _load(session_maker, item_id)).waiting_reason is None
    launched.assert_called_once()


@pytest.mark.asyncio
async def test_queue_model_wide_reason_set_and_cleared(test_engine):
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    item_id = await _seed(session_maker, 0.4, target_model="H2D", pinned=False)

    launched = await _check_queue(session_maker, _status("0.2"))
    item = await _load(session_maker, item_id)
    assert item.printer_id is None
    assert item.waiting_reason == "Nozzle not available: 0.4 mm"
    launched.assert_not_called()

    launched = await _check_queue(session_maker, _status("0.4"))
    item = await _load(session_maker, item_id)
    assert item.printer_id == 3
    assert item.waiting_reason is None
    launched.assert_called_once()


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

        # Merely busy printers that have the nozzle keep the ordinary busy reason.
        statuses[right.id] = _status("0.4")
        found = await scheduler._find_idle_printer_for_model(db_session, "X1C", {right.id}, sliced_nozzle=0.4)
        assert found[0] is None
        assert found[1].startswith("Busy")
        assert "Nozzle" not in found[1]

        # Without a sliced diameter nothing is filtered.
        found = await scheduler._find_idle_printer_for_model(db_session, "X1C", set())
        assert found[0] is not None


# ---------------------------------------------------------------------------
# Cross-model variants carry their own diameter
# ---------------------------------------------------------------------------


def test_variants_use_their_own_diameter():
    def variant(vid, model, diameter):
        return SimpleNamespace(
            id=vid,
            position=vid,
            attempt_count=0,
            target_model=model,
            required_filament_types=None,
            filament_overrides=None,
            library_file=SimpleNamespace(deleted_at=None, file_metadata={"nozzle_diameter": diameter}),
        )

    item = SimpleNamespace(variants=[variant(1, "H2S", 0.4), variant(2, "H2C", "0.6")])
    assert [c.sliced_nozzle for c in _candidates_for(item)] == [0.4, 0.6]


# ---------------------------------------------------------------------------
# Dispatch backstop
# ---------------------------------------------------------------------------


async def _defer(session_maker, *, target_model, status="pending", heat_soak_complete=False):
    async with session_maker() as db:
        db.add(Printer(id=3, name="Bench", serial_number="S3", ip_address="10.0.0.3", access_code="x", model="H2D"))
        await db.flush()
        db.add(PrintQueueItem(id=1, printer_id=3, target_model=target_model, position=1, status=status))
        await db.commit()
    async with session_maker() as db:
        item = await db.get(PrintQueueItem, 1)
        printer = await db.get(Printer, 3)
        with patch("backend.app.services.print_scheduler.printer_manager.get_status", return_value=_status("0.2")):
            deferred = await _defer_incompatible_dispatch(
                db, item, printer, None, heat_soak_complete=heat_soak_complete, sliced_nozzle=0.4
            )
    assert deferred
    return await _load(session_maker, 1)


@pytest.mark.asyncio
async def test_backstop_returns_model_wide_item_to_the_model_pool(test_engine):
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    item = await _defer(session_maker, target_model="H2D")
    assert item.status == "pending"
    assert item.printer_id is None
    assert item.waiting_reason == "Nozzle not available: 0.4 mm"


@pytest.mark.asyncio
async def test_backstop_keeps_pinned_item_on_its_printer(test_engine):
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    item = await _defer(session_maker, target_model=None)
    assert item.printer_id == 3
    assert item.waiting_reason == "Nozzle not available: 0.4 mm"


@pytest.mark.asyncio
@pytest.mark.parametrize("target_model", [None, "H2D"])
async def test_nozzle_hold_after_heat_soak_is_a_plain_hold_end_to_end(test_engine, target_model):
    """The finalizer must switch the heaters off but not stop or error the job."""
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    scheduler = PrintScheduler()
    async with session_maker() as db:
        db.add(Printer(id=3, name="Bench", serial_number="S3", ip_address="10.0.0.3", access_code="x", model="H2D"))
        await db.flush()
        archive = PrintArchive(
            printer_id=3,
            filename="a.3mf",
            file_path="archives/a.3mf",
            file_size=1,
            nozzle_diameter=0.4,
            status="completed",
        )
        db.add(archive)
        await db.flush()
        db.add(
            PrintQueueItem(
                id=1,
                printer_id=3,
                target_model=target_model,
                archive_id=archive.id,
                position=1,
                status="dispatching",
                chamber_heat_soak=True,
                force_color_match=False,
                preheat_owner=scheduler._heat_soak.owner,
            )
        )
        await db.commit()

    client = MagicMock()
    with (
        patch("backend.app.services.print_scheduler.async_session", session_maker),
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", return_value=True),
        patch("backend.app.services.print_scheduler.printer_manager.get_status", return_value=_status("0.2")),
        patch("backend.app.services.chamber_heat_soak.printer_manager.get_client", return_value=client),
        patch("backend.app.services.chamber_heat_soak.printer_manager.is_connected", return_value=True),
        patch.object(scheduler, "_power_off_if_needed", AsyncMock()),
    ):
        await scheduler._dispatch_after_heat_soak(1)

    item = await _load(session_maker, 1)
    assert item.status == "pending"
    assert item.waiting_reason == "Nozzle not available: 0.4 mm"
    assert item.manual_start is False
    assert item.error_message is None
    assert item.completed_at is None
    async with session_maker() as db:
        assert (await db.get(Printer, 3)).heat_soak_shutdown_pending is True
    client.set_bed_temperature.assert_called_once_with(0)

    # A model-wide item is returned to the pool by the next queue pass.
    if target_model:
        await _check_queue(session_maker, _status("0.2"))
        assert (await _load(session_maker, 1)).printer_id is None


@pytest.mark.asyncio
async def test_start_print_backstop_for_library_file(test_engine):
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    async with session_maker() as db:
        db.add(Printer(id=3, name="Bench", serial_number="S3", ip_address="10.0.0.3", access_code="x", model="H2D"))
        library_file = LibraryFile(
            filename="lib.3mf",
            file_path="/nonexistent/lib.3mf",
            file_type="3mf",
            file_size=1,
            file_metadata={"nozzle_diameter": 0.6},
        )
        db.add(library_file)
        await db.flush()
        db.add(PrintQueueItem(id=1, printer_id=3, library_file_id=library_file.id, position=1, status="pending"))
        await db.commit()

    scheduler = PrintScheduler()
    with (
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", return_value=True),
        patch("backend.app.services.print_scheduler.printer_manager.get_status", return_value=_status("0.4")),
        patch.object(scheduler, "_power_off_if_needed", AsyncMock()),
    ):
        async with session_maker() as db:
            await scheduler._start_print(db, await db.get(PrintQueueItem, 1))

    item = await _load(session_maker, 1)
    assert item.status == "pending"
    assert item.waiting_reason == "Nozzle not available: 0.6 mm"
    assert item.error_message is None
