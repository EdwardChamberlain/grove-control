"""The one way to add jobs to the print queue.

Every creator (the queue API, the webhook, the library's bulk add and virtual
printer queue mode) goes through :func:`enqueue_items`, so queue position,
default filament overrides, the commit and what has to happen after it live in
one place. Validation, permissions and error responses stay with the caller.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.websocket import ws_manager
from backend.app.models.print_queue import PrintQueueItem, PrintQueueVariant
from backend.app.services.filament_requirements import (
    build_queue_filament_overrides,
    extract_filament_requirements,
    overrides_for_plate,
)
from backend.app.services.print_scheduler import scheduler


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
    interval.

    Raises ``ValueError``, before anything is written, if a job's requested
    filament overrides do not fit its source file.
    """
    if not jobs:
        return []

    # Parse and validate every job before touching the queue.
    prepared = [(job, _filament_overrides_json(job)) for job in jobs]
    count = sum(job.quantity for job in jobs)
    position = await _claim_positions(db, printer_id, count, insert_position)

    items: list[PrintQueueItem] = []
    for job, filament_overrides in prepared:
        for _ in range(job.quantity):
            item = PrintQueueItem(
                **job.values,
                printer_id=printer_id,
                plate_id=job.plate_id,
                filament_overrides=filament_overrides,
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
    return items
