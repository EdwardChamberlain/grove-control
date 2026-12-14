"""Queue-stage nozzle hold (#436), through the matching service's job-fit check.

A pending job whose sliced nozzle diameter is not fitted (or parked in an H2C rack) is held with
NOZZLE_HOLD instead of failing at dispatch. The hold clears when a matching
nozzle is fitted, and unknown data never holds a job. The decision itself is ``check_fit`` in
``filament_match_service`` (see tests/unit/services/test_filament_match_nozzle_fit.py); these
drive it through the scheduler's queue pass, model-wide selection and dispatch backstop.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.models.archive import PrintArchive
from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.app.services.filament_match_service import assign_trays
from backend.app.services.filament_matcher import JobSlot
from backend.app.services.print_scheduler import (
    PrintScheduler,
    _candidates_for,
    _defer_dispatch,
)

NOZZLE_HOLD = "Nozzle not available: 0.4 mm"
# Any PLA tray satisfies this slot, so the material check never interferes with the nozzle.
SLOT = JobSlot(slot_id=1, type="PLA", match_finish=False, match_colour=False)


def _status(*diameters: str, rack=None):
    return SimpleNamespace(
        nozzles=[SimpleNamespace(nozzle_diameter=d) for d in diameters],
        nozzle_rack=rack or [],
        raw_data={"ams": [{"id": 0, "tray": [{"id": 0, "tray_type": "PLA", "tray_color": "FF0000FF"}]}], "vt_tray": []},
        ams_filament_backup=None,
        fila_switch=None,
        state="IDLE",
    )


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


async def _check_queue(session_maker, status, *, idle=True, connected=True, interlock=None):
    scheduler = PrintScheduler()
    plug = SimpleNamespace(id=1, auto_on=True, enabled=True, controls_printer_power=True)
    power_on = AsyncMock(return_value=True)

    async def bool_setting(_db, key, default=False):
        return default

    with (
        patch("backend.app.services.print_scheduler.async_session", session_maker),
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", return_value=connected),
        patch("backend.app.services.print_scheduler.printer_manager.get_status", return_value=status),
        patch(
            "backend.app.services.print_scheduler.ha_sensor_manager.blocked_printers",
            AsyncMock(return_value=interlock or {}),
        ),
        patch.object(scheduler, "_get_smart_plugs", AsyncMock(return_value=[plug])),
        patch.object(scheduler, "_power_on_and_wait", power_on),
        patch("backend.app.services.print_scheduler.notification_service.on_queue_job_waiting", AsyncMock()),
        patch("backend.app.services.print_scheduler.notification_service.on_queue_job_assigned", AsyncMock()),
        patch.object(scheduler, "_get_bool_setting", side_effect=bool_setting),
        patch.object(scheduler, "_item_slots", AsyncMock(return_value=[SLOT])),
        patch("backend.app.services.print_scheduler.job_slots", AsyncMock(return_value=[SLOT])),
        patch.object(scheduler, "_recover_stale_dispatches", AsyncMock()),
        patch.object(scheduler, "_check_heat_soaks", AsyncMock(return_value=set())),
        patch.object(scheduler, "_check_scheduled_dryings", AsyncMock()),
        patch.object(scheduler, "_check_auto_drying", AsyncMock()),
        patch.object(scheduler, "_block_on_filament_deficit", AsyncMock(return_value=False)),
        patch.object(scheduler, "_prepare_drying_for_dispatch", AsyncMock(return_value=True)),
        patch.object(scheduler, "_is_printer_idle", return_value=idle),
        patch.object(scheduler, "_launch_uploads", MagicMock()) as launched,
    ):
        await scheduler.check_queue()
        launched.power_on = power_on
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
    assert item.waiting_reason == NOZZLE_HOLD
    assert item.error_message is None
    launched.assert_not_called()

    # The printer is idle, so nothing else overwrites the reason: it must be
    # the nozzle clear that removes it, and the job then dispatches.
    launched = await _check_queue(session_maker, _status("0.4"))
    item = await _load(session_maker, item_id)
    assert item.waiting_reason is None
    launched.assert_called_once()


@pytest.mark.asyncio
async def test_queue_shows_the_nozzle_hold_on_a_busy_printer(test_engine):
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    item_id = await _seed(session_maker, 0.4, waiting_reason="Waiting for printer reservation on Bench")

    await _check_queue(session_maker, _status("0.2"), idle=False)
    assert (await _load(session_maker, item_id)).waiting_reason == NOZZLE_HOLD

    # Once the nozzle is fitted the hold clears and the ordinary busy reason applies again.
    await _check_queue(session_maker, _status("0.4"), idle=False)
    assert not ((await _load(session_maker, item_id)).waiting_reason or "").startswith("Nozzle")


@pytest.mark.asyncio
async def test_queue_returns_a_model_item_to_the_pool_while_its_printer_is_busy(test_engine):
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    item_id = await _seed(session_maker, 0.4, target_model="H2D")

    await _check_queue(session_maker, _status("0.2"), idle=False)
    item = await _load(session_maker, item_id)
    assert item.printer_id is None
    assert item.waiting_reason == NOZZLE_HOLD


@pytest.mark.asyncio
async def test_queue_does_not_power_on_a_printer_for_a_job_that_cannot_fit(test_engine):
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    item_id = await _seed(session_maker, 0.4)

    launched = await _check_queue(session_maker, _status("0.2"), connected=False)
    launched.power_on.assert_not_called()
    assert (await _load(session_maker, item_id)).waiting_reason == NOZZLE_HOLD

    # A job that does fit still powers the printer on.
    await _check_queue(session_maker, _status("0.4"), connected=False)
    launched = await _check_queue(session_maker, _status("0.4"), connected=False)
    assert launched.power_on.called


@pytest.mark.asyncio
async def test_queue_nozzle_hold_comes_before_the_ha_interlock(test_engine):
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    item_id = await _seed(session_maker, 0.4)

    await _check_queue(session_maker, _status("0.2"), interlock={3: "Door open"})
    assert (await _load(session_maker, item_id)).waiting_reason == NOZZLE_HOLD

    await _check_queue(session_maker, _status("0.4"), interlock={3: "Door open"})
    assert (await _load(session_maker, item_id)).waiting_reason == "Waiting on Door open"


@pytest.mark.asyncio
async def test_queue_clears_only_the_nozzle_reason(test_engine):
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    item_id = await _seed(session_maker, 0.4, waiting_reason="Waiting for filament: PLA")
    await _check_queue(session_maker, _status("0.4"))
    assert (await _load(session_maker, item_id)).waiting_reason == "Waiting for filament: PLA"


@pytest.mark.asyncio
async def test_queue_nozzle_hold_replaces_stale_reason(test_engine):
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    item_id = await _seed(session_maker, 0.4, waiting_reason="Waiting for AMS drying to complete")
    await _check_queue(session_maker, _status("0.2"))
    assert (await _load(session_maker, item_id)).waiting_reason == NOZZLE_HOLD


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
    assert item.waiting_reason == NOZZLE_HOLD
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
        assert found == (None, NOZZLE_HOLD)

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
            filament_overrides=None,
            library_file_id=vid,
            plate_id=None,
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
        deferred = await _defer_dispatch(db, item, printer, NOZZLE_HOLD, heat_soak_complete=heat_soak_complete)
    assert deferred
    return await _load(session_maker, 1)


@pytest.mark.asyncio
async def test_backstop_returns_model_wide_item_to_the_model_pool(test_engine):
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    item = await _defer(session_maker, target_model="H2D")
    assert item.status == "pending"
    assert item.printer_id is None
    assert item.waiting_reason == NOZZLE_HOLD


@pytest.mark.asyncio
async def test_backstop_keeps_pinned_item_on_its_printer(test_engine):
    session_maker = async_sessionmaker(test_engine, expire_on_commit=False)
    item = await _defer(session_maker, target_model=None)
    assert item.printer_id == 3
    assert item.waiting_reason == NOZZLE_HOLD


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("target_model", "hold_reason"),
    [(None, NOZZLE_HOLD), ("H2D", NOZZLE_HOLD), (None, "Material not available: PLA #FF0000")],
)
async def test_fit_hold_after_heat_soak_is_a_plain_hold_end_to_end(test_engine, target_model, hold_reason):
    """The finalizer must switch the heaters off but not stop or error the job, for any fit hold."""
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
        # A material miss comes from the tray assignment; the nozzle one is real.
        patch(
            "backend.app.services.print_scheduler.assign_trays",
            AsyncMock(return_value=(None, hold_reason)) if hold_reason != NOZZLE_HOLD else assign_trays,
        ),
    ):
        await scheduler._dispatch_after_heat_soak(1)

    item = await _load(session_maker, 1)
    assert item.status == "pending"
    assert item.waiting_reason == hold_reason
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
