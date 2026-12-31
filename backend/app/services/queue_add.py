"""The one way to add jobs to the print queue.

Every creator (the queue API, the webhook, the library's bulk add and virtual
printer queue mode) goes through :func:`enqueue_items`, so queue position,
default filament overrides, the print-time estimate, the commit and what has to
happen after it (including the "job added" events) live in one place.
Validation, permissions, error responses and who created a job stay with the
caller.
"""

import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core import database
from backend.app.core.tasks import spawn_background_task
from backend.app.core.websocket import ws_manager
from backend.app.models.archive import PrintArchive
from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem, PrintQueueVariant
from backend.app.models.printer import Printer
from backend.app.services.filament_requirements import (
    build_queue_filament_overrides,
    extract_filament_requirements,
    overrides_for_plate,
)
from backend.app.services.mqtt_relay import mqtt_relay
from backend.app.services.notification_service import notification_service
from backend.app.services.print_scheduler import scheduler
from backend.app.utils.threemf_tools import extract_print_time_from_3mf

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class QueueJob:
    """A job to add to the queue.

    ``source_path`` is the sliced file the filament overrides are read from, and
    ``requested_overrides`` are the client's choices on top of it. ``values`` and
    ``variants`` hold any other column values for the queue item and its
    cross-model candidates. ``quantity`` adds that many identical copies.
    """

    source_path: Path | None = None
    plate_id: int | None = None
    requested_overrides: list[dict] | None = None
    default_match: bool = True
    quantity: int = 1
    values: Mapping[str, Any] = field(default_factory=dict)
    variants: Sequence[Mapping[str, Any]] = ()


def _filament_overrides_json(job: QueueJob) -> str | None:
    path = job.source_path
    requirements = extract_filament_requirements(path, job.plate_id) if path and path.exists() else []
    overrides = build_queue_filament_overrides(
        requirements,
        overrides_for_plate(
            job.requested_overrides,
            path,
            job.plate_id,
            plate_requirements=requirements,
            keep_unknown=True,
        ),
        default_match=job.default_match,
    )
    return json.dumps(overrides) if overrides else None


async def _source_record(
    db: AsyncSession, archive_id: int | None, library_file_id: int | None
) -> PrintArchive | LibraryFile | None:
    if archive_id:
        return await db.get(PrintArchive, archive_id)
    if library_file_id:
        return await db.get(LibraryFile, library_file_id)
    return None


async def _print_time_seconds(db: AsyncSession, job: QueueJob) -> int | None:
    """The slicer's estimate for a job, or ``None`` if its file has none."""
    if job.variants:
        # No printer is known yet, so take the shortest candidate. Resolution
        # replaces it with the one that actually runs.
        return min((v["print_time_seconds"] for v in job.variants if v.get("print_time_seconds")), default=None)

    path = job.source_path
    if job.plate_id and path and path.exists():
        plate_time = extract_print_time_from_3mf(path, job.plate_id)
        if plate_time is not None:
            return plate_time

    record = await _source_record(db, job.values.get("archive_id"), job.values.get("library_file_id"))
    if isinstance(record, PrintArchive):
        return record.print_time_seconds
    if isinstance(record, LibraryFile):
        return (record.file_metadata or {}).get("print_time_seconds")
    return None


@dataclass(frozen=True)
class _JobAdded:
    """What a "job added" event says, as the job was when it was added.

    The job may be assigned, changed or deleted before the event is sent, so nothing is read back from the queue.
    """

    item_id: int
    quantity: int
    filename: str
    printer_id: int | None
    printer_name: str | None
    target_model: str | None


async def _publish_job_added(event: _JobAdded) -> None:
    try:
        await mqtt_relay.on_queue_job_added(
            job_id=event.item_id,
            filename=event.filename,
            printer_id=event.printer_id,
            printer_name=event.printer_name,
        )
    except Exception:
        logger.warning("Queue item %s: MQTT job-added message failed", event.item_id, exc_info=True)


async def _notify_job_added(event: _JobAdded) -> None:
    job_name = (event.filename or f"Job #{event.item_id}").replace(".gcode.3mf", "").replace(".3mf", "")
    if event.quantity > 1:
        job_name = f"{job_name} ×{event.quantity}"
    async with database.async_session() as db:
        await notification_service.on_queue_job_added(
            job_name=job_name,
            target=event.printer_name or (f"Any {event.target_model}" if event.target_model else "Unassigned"),
            db=db,
            printer_id=event.printer_id,
            printer_name=event.printer_name,
        )


async def _announce_jobs(events: Sequence[_JobAdded]) -> None:
    """Announce each added job. A failure does not stop the remaining ones."""
    # MQTT first, so a slow notification provider does not hold back the messages.
    for event in events:
        await _publish_job_added(event)
    for event in events:
        try:
            await _notify_job_added(event)
        except Exception:
            logger.warning("Queue item %s: job-added notification failed", event.item_id, exc_info=True)


async def _claim_positions(db: AsyncSession, printer_id: int | None, count: int, insert_position: int | None) -> int:
    """Return the first of ``count`` consecutive positions for new pending jobs.

    Jobs are numbered among the pending jobs for the same printer, or among all
    pending jobs with no printer. They go at the end unless ``insert_position``
    is given, which shifts the jobs from that position down to make room.
    """
    scope = (
        PrintQueueItem.printer_id == printer_id if printer_id is not None else PrintQueueItem.printer_id.is_(None),
        PrintQueueItem.status == "pending",
    )

    # Serialise concurrent inserts into the same scope (#1625-followup): two
    # could otherwise read the same MAX(position), and an empty scope has no rows
    # to lock. The transaction-scoped lock is released at commit or rollback.
    # SQLite serialises writes itself. The dialect comes from the session's own
    # binding because tests run SQLite while the settings name PostgreSQL.
    if db.get_bind().dialect.name == "postgresql":
        # 1625 namespaces the lock away from other advisory locks.
        await db.execute(text("SELECT pg_advisory_xact_lock(1625, :k)"), {"k": printer_id or 0})

    max_position = (await db.execute(select(func.max(PrintQueueItem.position)).where(*scope))).scalar() or 0
    if insert_position is None:
        return max_position + 1

    start = min(max(1, insert_position), max_position + 1)
    await db.execute(
        update(PrintQueueItem)
        .where(*scope)
        .where(PrintQueueItem.position >= start)
        .values(position=PrintQueueItem.position + count)
    )
    return start


async def enqueue_items(
    db: AsyncSession,
    jobs: Sequence[QueueJob],
    *,
    printer_id: int | None,
    insert_position: int | None = None,
) -> list[PrintQueueItem]:
    """Add ``jobs`` to one printer's queue (or the unassigned queue) and commit.

    The items are returned in queue order. Connected clients are told the queue
    changed and the scheduler is woken, so a new job does not wait out its poll
    interval. Each job's "job added" MQTT message and notification are sent in the
    background.

    Raises ``ValueError``, before anything is written, if a job's requested
    filament overrides do not fit its source file.
    """
    if not jobs:
        return []

    # Parse and validate every job before touching the queue.
    prepared = [(job, _filament_overrides_json(job), await _print_time_seconds(db, job)) for job in jobs]
    count = sum(job.quantity for job in jobs)
    # Read what the events need now, before the job can change.
    filenames = []
    for job in jobs:
        record = await _source_record(db, job.values.get("archive_id"), job.values.get("library_file_id"))
        filenames.append(record.filename if record else "")
    printer = await db.get(Printer, printer_id) if printer_id is not None else None
    printer_name = printer.name if printer else None
    position = await _claim_positions(db, printer_id, count, insert_position)

    items: list[PrintQueueItem] = []
    for job, filament_overrides, print_time_seconds in prepared:
        for _ in range(job.quantity):
            item = PrintQueueItem(
                **job.values,
                printer_id=printer_id,
                plate_id=job.plate_id,
                filament_overrides=filament_overrides,
                print_time_seconds=print_time_seconds,
                position=position + len(items),
                status="pending",
            )
            # Each copy gets its own candidate rows: attempt counts are per item,
            # and copies must be free to land on different printers.
            if job.variants:
                item.variants.extend(PrintQueueVariant(**values) for values in job.variants)
            db.add(item)
            items.append(item)

    await db.commit()
    await ws_manager.send_queue_work_changed()
    scheduler.wake()

    events: list[_JobAdded] = []
    first = 0
    for job, filename in zip(jobs, filenames, strict=True):
        events.append(
            _JobAdded(
                item_id=items[first].id,
                quantity=job.quantity,
                filename=filename,
                printer_id=printer_id,
                printer_name=printer_name,
                target_model=job.values.get("target_model"),
            )
        )
        first += job.quantity
    # In the background: a slow or failing provider must not delay or fail an
    # add that has already committed.
    spawn_background_task(_announce_jobs(events), name="queue-job-added")
    return items
