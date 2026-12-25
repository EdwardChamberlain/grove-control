"""The one way to add jobs to the queue (#485)."""

import ast
import json
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select

from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem
from backend.app.services.queue_add import QueueJob, enqueue_items

APP_DIR = Path(__file__).resolve().parents[2] / "app"


@pytest.fixture
def queue_events():
    """The two things that must happen after jobs are added."""
    with (
        patch("backend.app.core.websocket.ws_manager.send_queue_work_changed", new_callable=AsyncMock) as broadcast,
        patch("backend.app.services.print_scheduler.scheduler.wake") as wake,
    ):
        yield broadcast, wake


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


def test_only_enqueue_items_creates_queue_items():
    """A creator that builds rows itself would miss the broadcast and the scheduler wake."""
    creators = {
        path.relative_to(APP_DIR).as_posix()
        for path in APP_DIR.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "PrintQueueItem"
    }

    assert creators == {"services/queue_add.py"}, "Add jobs with services.queue_add.enqueue_items"
