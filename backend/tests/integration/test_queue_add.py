"""The one way to add jobs to the queue (#485)."""

import ast
import asyncio
import json
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.models.archive import PrintArchive
from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem
from backend.app.services.queue_add import QueueJob, _announce_jobs, enqueue_items

APP_DIR = Path(__file__).resolve().parents[2] / "app"


@pytest.fixture
def queue_events():
    """The two things that must happen after jobs are added."""
    with (
        patch("backend.app.core.websocket.ws_manager.send_queue_work_changed", new_callable=AsyncMock) as broadcast,
        patch("backend.app.services.print_scheduler.scheduler.wake") as wake,
    ):
        yield broadcast, wake


async def _events_sent() -> None:
    """Wait for the background "job added" events."""
    await asyncio.gather(*(t for t in asyncio.all_tasks() if t.get_name() == "queue-job-added"))


@pytest.fixture
def added_events(test_engine):
    """The MQTT message and notification sent for each added job."""
    sessions = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    with (
        patch("backend.app.core.database.async_session", sessions),
        patch("backend.app.services.queue_add._announce_jobs", _announce_jobs),
        patch("backend.app.services.mqtt_relay.mqtt_relay.on_queue_job_added", new_callable=AsyncMock) as mqtt,
        patch(
            "backend.app.services.notification_service.notification_service.on_queue_job_added",
            new_callable=AsyncMock,
        ) as notify,
    ):
        yield mqtt, notify


def _library_file(name: str, **metadata) -> LibraryFile:
    return LibraryFile(filename=name, file_path=name, file_type="3mf", file_size=1, file_metadata=metadata or None)


def _sliced_file(tmp_path: Path) -> Path:
    path = tmp_path / "job.gcode.3mf"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "Metadata/slice_info.config",
            '<config><plate><filament id="1" type="PETG" color="#0000FF" used_g="5"/></plate></config>',
        )
    return path


async def _add_existing(db, *rows: dict) -> None:
    db.add_all(PrintQueueItem(**row) for row in rows)
    await db.commit()


async def _positions(db, printer_id: int | None) -> list[int]:
    result = await db.execute(
        select(PrintQueueItem.position)
        .where(PrintQueueItem.printer_id == printer_id, PrintQueueItem.status == "pending")
        .order_by(PrintQueueItem.position)
        .execution_options(populate_existing=True)
    )
    return list(result.scalars().all())


@pytest.mark.asyncio
@pytest.mark.integration
async def test_appends_in_order_and_signals_once(db_session, printer_factory, queue_events, tmp_path):
    broadcast, wake = queue_events
    printer = await printer_factory()
    other = await printer_factory()
    await _add_existing(
        db_session,
        {"printer_id": printer.id, "position": 3, "status": "pending"},
        # Neither another printer's jobs nor finished ones count towards the position.
        {"printer_id": other.id, "position": 40, "status": "pending"},
        {"printer_id": printer.id, "position": 50, "status": "completed"},
    )

    items = await enqueue_items(
        db_session,
        [QueueJob(source_path=_sliced_file(tmp_path), quantity=2), QueueJob(plate_id=1)],
        printer_id=printer.id,
    )

    assert [item.position for item in items] == [4, 5, 6]
    assert [item.status for item in items] == ["pending"] * 3
    assert json.loads(items[0].filament_overrides) == [
        {"slot_id": 1, "type": "PETG", "color": "#0000FF", "force_color_match": True, "force_series_match": True}
    ]
    assert items[1].filament_overrides == items[0].filament_overrides
    assert items[2].filament_overrides is None
    broadcast.assert_awaited_once()
    wake.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize(("requested", "expected"), [(1, [1, 2]), (2, [2, 3]), (99, [3, 4])])
async def test_insert_position_shifts_later_jobs(db_session, queue_events, requested, expected):
    await _add_existing(db_session, {"position": 1, "status": "pending"}, {"position": 2, "status": "pending"})

    items = await enqueue_items(db_session, [QueueJob(quantity=2)], printer_id=None, insert_position=requested)

    assert [item.position for item in items] == expected
    assert await _positions(db_session, None) == [1, 2, 3, 4]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_each_copy_gets_its_own_variants(db_session, queue_events):
    library_file = LibraryFile(filename="a.gcode.3mf", file_path="a.gcode.3mf", file_type="3mf", file_size=1)
    db_session.add(library_file)
    await db_session.commit()
    variant = {"position": 0, "library_file_id": library_file.id, "target_model": "X1C"}

    items = await enqueue_items(db_session, [QueueJob(quantity=2, variants=[variant])], printer_id=None)

    for item in items:
        await db_session.refresh(item, ["variants"])
    assert [len(item.variants) for item in items] == [1, 1]
    assert items[0].variants[0].id != items[1].variants[0].id


@pytest.mark.asyncio
@pytest.mark.integration
async def test_a_bad_override_writes_and_signals_nothing(db_session, queue_events, tmp_path):
    broadcast, wake = queue_events
    await _add_existing(db_session, {"position": 1, "status": "pending"})
    jobs = [QueueJob(), QueueJob(source_path=_sliced_file(tmp_path), requested_overrides=[{"slot_id": 9}])]

    with pytest.raises(ValueError, match="unknown sliced filament slot"):
        await enqueue_items(db_session, jobs, printer_id=None, insert_position=1)

    assert await _positions(db_session, None) == [1]
    broadcast.assert_not_awaited()
    wake.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_no_jobs_signals_nothing(db_session, queue_events):
    broadcast, wake = queue_events

    assert await enqueue_items(db_session, [], printer_id=None) == []

    broadcast.assert_not_awaited()
    wake.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_each_job_is_announced_once(db_session, printer_factory, queue_events, added_events):
    mqtt, notify = added_events
    printer = await printer_factory(name="Bay 1")
    first, second = _library_file("benchy.gcode.3mf"), _library_file("cube.gcode.3mf")
    db_session.add_all([first, second])
    await db_session.commit()

    items = await enqueue_items(
        db_session,
        [
            QueueJob(quantity=2, values={"library_file_id": first.id}),
            QueueJob(values={"library_file_id": second.id}),
        ],
        printer_id=printer.id,
    )
    await _events_sent()

    assert [(c.kwargs["job_id"], c.kwargs["filename"]) for c in mqtt.await_args_list] == [
        (items[0].id, "benchy.gcode.3mf"),
        (items[2].id, "cube.gcode.3mf"),
    ]
    assert [(c.kwargs["job_name"], c.kwargs["target"]) for c in notify.await_args_list] == [
        ("benchy ×2", "Bay 1"),
        ("cube", "Bay 1"),
    ]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_a_failed_event_does_not_fail_the_add(db_session, queue_events, added_events):
    mqtt, notify = added_events
    mqtt.side_effect = notify.side_effect = RuntimeError("offline")

    items = await enqueue_items(db_session, [QueueJob(), QueueJob()], printer_id=None)

    await _events_sent()

    assert len(items) == 2
    assert notify.await_count == 2


@pytest.mark.asyncio
@pytest.mark.integration
async def test_adding_does_not_wait_for_the_events(db_session, queue_events, added_events):
    _, notify = added_events
    mqtt = added_events[0]
    release = asyncio.Event()

    async def slow_provider(**_kwargs):
        await release.wait()

    notify.side_effect = slow_provider

    items = await asyncio.wait_for(enqueue_items(db_session, [QueueJob(), QueueJob()], printer_id=None), timeout=5)

    assert len(items) == 2
    # Both MQTT messages go out while the first notification is still waiting.
    async with asyncio.timeout(5):
        while not notify.await_count:
            await asyncio.sleep(0.01)
    assert mqtt.await_count == 2
    release.set()
    await _events_sent()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_events_describe_the_job_as_added(db_session, printer_factory, queue_events, added_events):
    """A job assigned or deleted before its event is sent is still announced as added."""
    _, notify = added_events
    printer = await printer_factory(name="Bay 1")

    first, second = await enqueue_items(
        db_session,
        [QueueJob(values={"target_model": "X1C"}), QueueJob(values={"target_model": "X1C"})],
        printer_id=None,
    )
    first.printer_id = printer.id
    await db_session.delete(second)
    await db_session.commit()
    await _events_sent()

    assert [(c.kwargs["target"], c.kwargs["printer_id"]) for c in notify.await_args_list] == [("Any X1C", None)] * 2


@pytest.mark.asyncio
@pytest.mark.integration
async def test_stores_the_estimate_from_the_jobs_file(db_session, queue_events, tmp_path):
    sliced = tmp_path / "plates.gcode.3mf"
    with zipfile.ZipFile(sliced, "w") as zf:
        zf.writestr(
            "Metadata/slice_info.config",
            '<config><plate><metadata key="index" value="2"/><metadata key="prediction" value="120"/></plate></config>',
        )
    archive = PrintArchive(filename="a.3mf", file_path=str(sliced), file_size=1, print_time_seconds=900)
    library_file = _library_file("b.gcode.3mf", print_time_seconds=300)
    db_session.add_all([archive, library_file])
    await db_session.commit()
    variant = {"position": 0, "library_file_id": library_file.id, "target_model": "X1C"}

    items = await enqueue_items(
        db_session,
        [
            QueueJob(source_path=sliced, plate_id=2, values={"archive_id": archive.id}),
            QueueJob(values={"archive_id": archive.id}),
            QueueJob(values={"library_file_id": library_file.id}),
            QueueJob(
                variants=[
                    {**variant, "print_time_seconds": 700},
                    {**variant, "position": 1, "target_model": "P1S", "print_time_seconds": 500},
                ]
            ),
            QueueJob(),
        ],
        printer_id=None,
    )

    assert [item.print_time_seconds for item in items] == [120, 900, 300, 500, None]


def test_only_enqueue_items_creates_queue_items():
    """A creator that builds rows itself would miss the broadcast and the scheduler wake."""
    creators = {
        path.relative_to(APP_DIR).as_posix()
        for path in APP_DIR.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "PrintQueueItem"
    }

    assert creators == {"services/queue_add.py"}, "Add jobs with services.queue_add.enqueue_items"
