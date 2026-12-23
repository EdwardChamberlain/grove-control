"""Print scheduler service - processes the print queue."""

import asyncio
import contextlib
import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.core.config import settings
from backend.app.core.database import async_session, run_with_retry
from backend.app.core.tasks import spawn_background_task
from backend.app.models.archive import PrintArchive
from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem, PrintQueueVariant
from backend.app.models.printer import Printer
from backend.app.models.scheduled_drying import ScheduledDrying
from backend.app.models.settings import Settings
from backend.app.models.smart_plug import SmartPlug
from backend.app.services import drying_preflight
from backend.app.services.bambu_ftp import (
    UploadCancelled,
    cache_3mf_download,
    delete_file_async,
    ftps_handshake_cooloff_deadline,
    get_ftp_retry_settings,
    upload_file_async,
    with_ftp_retry,
)
from backend.app.services.chamber_heat_soak import ChamberHeatSoak, abort_heat_soak, lock_queue_item
from backend.app.services.filament_deficit import compute_deficit_for_queue_item
from backend.app.services.filament_match_service import (
    NOZZLE_UNAVAILABLE_PREFIX,
    assign_trays,
    check_fit,
    fit_reason,
    is_fit_reason,
    job_sliced_nozzle,
    job_slots,
    no_slots_reason,
    nozzle_hold_reason,
    sliced_nozzle_diameter,
    unmatched_slots,
)
from backend.app.services.filament_matcher import JobSlot
from backend.app.services.ha_sensor_manager import ha_sensor_manager
from backend.app.services.notification_service import notification_service
from backend.app.services.printer_manager import (
    printer_manager,
    supports_drying,
    supports_drying_while_printing,
)
from backend.app.services.queue_hold import is_queue_held, queue_not_held
from backend.app.services.queue_waiting import (
    BUSY_PREFIX,
    DRYING_STOP_FAILED_MESSAGE,
    PRINTER_RESERVATION_PREFIX,
    STOPPING_DRYING_MESSAGE,
    UPLOAD_POOL_WAITING_PREFIX,
    WAITING_FOR_DRYING_MESSAGE,
    waiting_reason_needs_action,
)
from backend.app.services.smart_plug_manager import smart_plug_manager
from backend.app.services.temporary_files import is_temporary_file, should_remove_after_dispatch
from backend.app.utils.filename import derive_remote_filename
from backend.app.utils.local_time import utcnow_naive
from backend.app.utils.printer_models import is_gcode_compatible, normalize_printer_model

logger = logging.getLogger(__name__)

# Bambu firmware states that mean the project_file has actually been accepted
# and the printer is now processing / running / paused mid-print. Used by the
# dispatch watchdog (#1370): a transition into one of these states means the
# print landed, anything else (e.g. FINISH -> IDLE after the user dismisses
# a post-print prompt) is NOT a valid "command landed" signal even though the
# state value did change. SLICING is included because some firmwares park
# briefly in SLICING between PREPARE and RUNNING while parsing the g-code.
_ACTIVE_PRINT_STATES: frozenset[str] = frozenset({"PREPARE", "SLICING", "RUNNING", "PAUSE"})
# Conservative rollout default: existing installations retain one printer
# session at a time until an operator explicitly raises the limit.
DEFAULT_QUEUE_MAX_CONCURRENT_UPLOADS = 1
MAX_QUEUE_CONCURRENT_UPLOADS = 16
_WAITING_FOR_DRYING_MESSAGE = WAITING_FOR_DRYING_MESSAGE
_STOPPING_DRYING_MESSAGE = STOPPING_DRYING_MESSAGE
_DRYING_STOP_FAILED_MESSAGE = DRYING_STOP_FAILED_MESSAGE
_UPLOAD_POOL_WAITING_PREFIX = UPLOAD_POOL_WAITING_PREFIX
_DRYING_WAITING_MESSAGES: frozenset[str] = frozenset(
    {
        _WAITING_FOR_DRYING_MESSAGE,
        _STOPPING_DRYING_MESSAGE,
        _DRYING_STOP_FAILED_MESSAGE,
    }
)
SCHEDULED_DRYING_RETENTION_DAYS = 7
SCHEDULED_DRYING_PRUNE_INTERVAL_SECONDS = 60 * 60
_DISPATCH_REVIEW_MESSAGE = (
    "Printer did not provide a correlated active-state confirmation; "
    "dispatch held for manual review to avoid a duplicate print."
)


def _queue_status_from_dispatch_telemetry(printer_status, dispatch_subtask_id: str | None) -> str | None:
    """Map telemetry for this exact dispatch to its queue lifecycle state."""
    expected_id = str(dispatch_subtask_id).strip() if dispatch_subtask_id is not None else ""
    reported_id = getattr(printer_status, "subtask_id", None) if printer_status else None
    reported_id = str(reported_id).strip() if reported_id is not None else ""
    if not expected_id or expected_id == "0" or reported_id != expected_id:
        return None

    state = getattr(printer_status, "state", None)
    if state in _ACTIVE_PRINT_STATES:
        return "printing"
    if state == "FINISH":
        return "completed"
    if state == "FAILED":
        return "failed"
    return "dispatching"


@dataclass(slots=True)
class _ModelCandidate:
    """One (file, printer model) pair the model-based matcher may try.

    Model-based assignment used to have exactly one of these per item, held
    directly in the item's own columns. Cross-model queue items (#671) have
    several, held in ``print_queue_variants``. Both shapes are normalised into
    this so the matching, the cross-model gate and the waiting-reason handling
    are written once and an item without variants provably takes the same path
    it took before variants existed.

    ``variant`` is None for the item's own columns and set for a real variant
    row, which is what :meth:`PrintScheduler._resolve_variant` writes onto the
    item once that candidate wins.
    """

    target_model: str | None
    sliced_for: str | None
    filament_overrides: str | None
    variant: "PrintQueueVariant | None" = None
    # Where the 3MF for this candidate comes from, so its slots can be read.
    archive_id: int | None = None
    library_file_id: int | None = None
    plate_id: int | None = None
    sliced_nozzle: float | None = None


def _sliced_for_model(archive, library_file) -> str | None:
    """Model a 3MF declares it was sliced for, from whichever source holds it."""
    if archive is not None:
        return archive.sliced_for_model
    if library_file is not None and library_file.file_metadata:
        return library_file.file_metadata.get("sliced_for_model")
    return None


def _returns_to_pool(item, reason: str) -> bool:
    """Whether a hold sends a model-assigned item back to the model pool.

    A nozzle hold is about one printer, not the job: another printer of the model may have the
    nozzle, so the item gives up its printer. A job pinned to one printer (no target model) stays.
    """
    return bool(item.target_model) and reason.startswith(NOZZLE_UNAVAILABLE_PREFIX)


def _incompatible_sliced_model_reason(sliced_for_model: str | None, printer) -> str | None:
    """Return an actionable reason when a sliced file cannot target a printer."""
    if not sliced_for_model or not printer or is_gcode_compatible(sliced_for_model, printer.model):
        return None
    return f"Incompatible sliced file: was sliced for {sliced_for_model}, but printer {printer.name} is {printer.model}"


async def _defer_incompatible_dispatch(
    db: AsyncSession,
    item: PrintQueueItem,
    printer,
    sliced_for_model: str | None,
    *,
    heat_soak_complete: bool = False,
    remote_path: str | None = None,
    ftp_timeout: int | None = None,
) -> bool:
    """Keep an incompatible job pending and clean up a file already uploaded."""
    reason = _incompatible_sliced_model_reason(sliced_for_model, printer)
    if not reason:
        return False
    return await _defer_dispatch(
        db,
        item,
        printer,
        reason,
        heat_soak_complete=heat_soak_complete,
        stop_retry=heat_soak_complete,
        remote_path=remote_path,
        ftp_timeout=ftp_timeout,
    )


async def _defer_dispatch(
    db: AsyncSession,
    item: PrintQueueItem,
    printer,
    reason: str,
    *,
    heat_soak_complete: bool = False,
    stop_retry: bool = False,
    remote_path: str | None = None,
    ftp_timeout: int | None = None,
) -> bool:
    """Return a job to the queue, pending and held with ``reason``, and clean up an uploaded file.

    ``stop_retry`` also sets ``manual_start`` and ``error_message`` so a heat-soak handoff does not
    immediately try the same bad target. Always returns True so callers can ``return`` on it.
    """
    current = await lock_queue_item(db, item.id)
    if heat_soak_complete:
        owns_handoff = bool(
            current
            and current.status == "dispatching"
            and current.preheat_owner is None
            and current.dispatch_subtask_id is None
        )
    else:
        owns_handoff = bool(current and current.status == "pending")

    if owns_handoff:
        current.waiting_reason = reason
        if _returns_to_pool(current, reason) and not heat_soak_complete:
            # After a heat soak the abort below still needs the printer; the queue stage returns
            # the item to the pool on its next pass.
            current.printer_id = None
        if stop_retry:
            # The heat-soak finalizer returns this item to pending and turns
            # its heaters off. It must not immediately try the same bad target.
            current.manual_start = True
            current.error_message = reason
        await db.commit()
    else:
        await db.rollback()

    if remote_path:
        try:
            await delete_file_async(
                printer.ip_address,
                printer.access_code,
                remote_path,
                socket_timeout=ftp_timeout,
                printer_model=printer.model,
                respect_handshake_cooloff=False,
            )
        except Exception as cleanup_error:
            logger.warning(
                "Queue item %s: failed to remove incompatible uploaded file %s: %s",
                item.id,
                remote_path,
                cleanup_error,
            )

    logger.info("Queue item %s: dispatch deferred - %s", item.id, reason)
    return True


def _candidates_for(item: PrintQueueItem) -> list[_ModelCandidate]:
    """Candidate files for ``item``, best first.

    An item with no variant rows yields exactly one candidate built from its own
    columns — the pre-#671 behaviour, unchanged.

    Variants come back least-attempted first, ties broken by the user's
    ``position``. On the first pass every count is zero, so this is purely the
    user's priority order. After a start-watchdog bounce the printer that failed
    drops behind, so the next lap tries the other machine rather than spending the
    item's whole retry budget on the one that is wedged. Once every candidate has
    been tried equally often they cycle again, which keeps the item-level
    ``DISPATCH_MAX_ATTEMPTS`` bound from #2555 intact — a job with alternatives
    still gives up, it just does not give up without trying them.
    """
    variants = getattr(item, "variants", None) or []
    if not variants:
        if not item.archive_id and not item.library_file_id:
            # Nothing to print at all. Dispatching would fail deep in the upload
            # on "No archive_id or library_file_id"; the caller holds the item
            # with an explanation instead.
            return []
        return [
            _ModelCandidate(
                target_model=item.target_model,
                sliced_for=_sliced_for_model(getattr(item, "archive", None), getattr(item, "library_file", None)),
                filament_overrides=item.filament_overrides,
                sliced_nozzle=sliced_nozzle_diameter(
                    getattr(item, "archive", None), getattr(item, "library_file", None)
                ),
                archive_id=item.archive_id,
                library_file_id=item.library_file_id,
                plate_id=item.plate_id,
            )
        ]

    # Drop candidates whose file is gone or in the trash. Both are reachable and
    # neither is covered by the schema: library deletes are soft (the row lives
    # on with ``deleted_at`` set, which no foreign key can express), and SQLite
    # ships with ``PRAGMA foreign_keys`` off, so the ON DELETE CASCADE never
    # fires there and a hard delete leaves the variant row pointing at nothing.
    usable = [v for v in variants if v.library_file is not None and v.library_file.deleted_at is None]

    ordered = sorted(usable, key=lambda v: (v.attempt_count or 0, v.position, v.id))
    return [
        _ModelCandidate(
            target_model=v.target_model,
            sliced_for=_sliced_for_model(None, v.library_file),
            filament_overrides=v.filament_overrides,
            variant=v,
            sliced_nozzle=sliced_nozzle_diameter(None, v.library_file),
            library_file_id=v.library_file_id,
            plate_id=v.plate_id,
        )
        for v in ordered
    ]


def _collapse_waiting_reasons(per_model: list[tuple[str | None, str]]) -> str | None:
    """Fold one waiting reason per candidate into a single line for the item.

    A cross-model item produces a reason per candidate, and pasting them
    together unlabelled reads as gibberish ("No idle printer; PETG not loaded"
    — on which machine?). Each reason is prefixed with its model, except in the
    single-candidate case where the item already displays its target model and
    the prefix would be noise.

    Identical reasons collapse rather than repeat, so three idle-less models
    read as one clause.

    When *every* candidate is merely busy the parts are joined with the ``" | "``
    separator :meth:`PrintScheduler._is_busy_only` already parses, and left
    unprefixed. That case must keep testing busy-only: a fleet that is simply
    printing needs no user action, and labelling the clauses would turn each pass
    over a two-model item into a "job waiting" notification.
    """
    reasons = [(model, reason) for model, reason in per_model if reason]
    if not reasons:
        return None
    if len(reasons) == 1:
        return reasons[0][1]

    distinct = list(dict.fromkeys(reason for _model, reason in reasons))
    if len(distinct) == 1:
        return distinct[0]

    if all(PrintScheduler._is_busy_only(reason) for _model, reason in reasons):
        return " | ".join(distinct)

    return "; ".join(f"{model or 'unassigned'}: {reason}" for model, reason in reasons)


def _candidate_model_label(candidates: list[_ModelCandidate]) -> str | None:
    """Human label for the models an item is waiting on ("H2S or H2C").

    Notifications take a single target model. For a cross-model item the item's
    own ``target_model`` is whichever variant happens to be first, which reads as
    a lie once it is the H2C that actually runs — so name all of them.
    """
    models = list(dict.fromkeys(c.target_model for c in candidates if c.target_model))
    if not models:
        return None
    return " or ".join(models)


class PrintScheduler:
    """Background scheduler that processes the print queue."""

    # Built-in drying presets per filament type (from BambuStudio filament profiles)
    # Format: { n3f_temp, n3s_temp, n3f_hours, n3s_hours }
    DEFAULT_DRYING_PRESETS: dict[str, dict[str, int]] = {
        "PLA": {"n3f": 45, "n3s": 45, "n3f_hours": 12, "n3s_hours": 12},
        "PETG": {"n3f": 65, "n3s": 65, "n3f_hours": 12, "n3s_hours": 12},
        "TPU": {"n3f": 65, "n3s": 75, "n3f_hours": 12, "n3s_hours": 18},
        "ABS": {"n3f": 65, "n3s": 80, "n3f_hours": 12, "n3s_hours": 8},
        "ASA": {"n3f": 65, "n3s": 80, "n3f_hours": 12, "n3s_hours": 8},
        "PA": {"n3f": 65, "n3s": 85, "n3f_hours": 12, "n3s_hours": 12},
        "PC": {"n3f": 65, "n3s": 80, "n3f_hours": 12, "n3s_hours": 8},
        "PVA": {"n3f": 65, "n3s": 85, "n3f_hours": 12, "n3s_hours": 18},
    }

    def __init__(self):
        self._running = False
        # Set by `wake()` so a queue event (job added, plate cleared) starts the
        # next pass immediately instead of waiting out the poll interval.
        self._wake_event = asyncio.Event()
        # Archives made by dispatches in progress, by queue item id.
        self._new_archives: dict[int, int] = {}
        self._heat_soak = ChamberHeatSoak()
        self._check_interval = 30  # seconds
        self._fast_check_interval = 3  # seconds while dispatch work is draining
        self._power_on_wait_time = 180  # seconds to wait for printer after power on (3 min)
        self._power_on_check_interval = 10  # seconds between connection checks
        # Track which printers are currently auto-drying (printer_id -> start timestamp)
        self._drying_in_progress: dict[int, float] = {}
        # Printers with a running manual scheduled-drying row. Auto-drying must
        # not stop a cycle the user explicitly scheduled.
        self._scheduled_drying_printer_ids: set[int] = set()
        self._last_scheduled_drying_prune: float | None = None
        # Recovery completion is deliberately asynchronous, so do not start a
        # second completion chain if a slow side effect overlaps the next tick.
        self._terminal_dispatch_recoveries: set[int] = set()
        # `_recover_stale_dispatches` is restart recovery, not the owner of a
        # fresh dispatch. Set when the scheduler loop starts so rows created by
        # this process remain with their dispatch-confirmation task.
        self._recovery_started_at: datetime | None = None
        # Queue rows remain pending while their per-item worker uploads and
        # prepares the durable dispatch reservation. Keep them out of later
        # selection passes and release the slot on every task outcome.
        self._inflight: dict[int, tuple[asyncio.Task, int | None]] = {}

    async def run(self):
        """Main loop - check queue every interval."""
        self._running = True
        self._recovery_started_at = datetime.now(timezone.utc)
        logger.info("Print scheduler started")

        await self._clear_stale_dispatch_claims()

        while self._running:
            # Clear before the pass: a wake that arrives while check_queue is
            # running leaves the event set and triggers another pass straight away.
            self._wake_event.clear()
            dispatched = False
            try:
                dispatched = await self.check_queue()
            except Exception as e:
                logger.error("Scheduler error: %s", e)

            interval = self._fast_check_interval if dispatched else self._check_interval
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._wake_event.wait(), timeout=interval)

    def wake(self) -> None:
        """Ask the scheduler to run a pass now instead of at the next interval.

        Call on events that can make a queued job startable: a job was added or a
        plate was cleared. Safe to call from any coroutine and when the scheduler
        is not running; repeated calls collapse into a single pass. The periodic
        poll remains as the fallback for time-based work.
        """
        self._wake_event.set()

    def stop(self):
        """Stop the scheduler."""
        self._running = False
        self._wake_event.set()  # let the loop exit now rather than after the interval
        # App shutdown also cancels the global task registry. Cancelling here
        # prevents a same-process restart from retaining upload reservations.
        for task, _printer_id in tuple(self._inflight.values()):
            if not task.done():
                task.cancel()
        logger.info("Print scheduler stopped")

    def cancel_inflight(self, item_id: int) -> bool:
        """Cancel a worker after its queue row has been cancelled or deleted."""
        entry = self._inflight.get(item_id)
        if not entry:
            return False
        task, _printer_id = entry
        if task.done():
            return False
        task.cancel()
        return True

    async def _clear_stale_dispatch_claims(self) -> None:
        """Release claims left by a process that stopped during dispatch."""
        try:
            async with async_session() as db:
                result = await db.execute(
                    update(PrintQueueItem).where(PrintQueueItem.dispatching_at.is_not(None)).values(dispatching_at=None)
                )
                await db.commit()
                if result.rowcount:
                    logger.info("Cleared %d stale queue dispatch claim(s)", result.rowcount)
        except Exception:
            logger.exception("Failed to clear stale queue dispatch claims")

    async def _recover_stale_dispatches(self, db: AsyncSession) -> None:
        """Reconcile durable dispatches left behind by a restart.

        A printer can take a while to expose PREPARE after accepting
        ``project_file``. Keep the dispatch reserved and promote it only when
        active telemetry reports that dispatch's submission id. Uncorrelated
        telemetry cannot prove rejection, so stale attempts remain held for
        manual review rather than risking an automatic duplicate print.
        """
        result = await db.execute(select(PrintQueueItem).where(PrintQueueItem.status == "dispatching"))
        dispatches = list(result.scalars().all())
        if not dispatches:
            return

        now = datetime.now(timezone.utc)
        stale_before = now.timestamp() - 270
        changed = False
        promoted_ids: list[int] = []
        terminal_dispatches: list[tuple[int, int, dict]] = []
        for item in dispatches:
            if self._recovery_started_at is not None and item.dispatched_at is not None:
                dispatched_at = item.dispatched_at
                if dispatched_at.tzinfo is None:
                    dispatched_at = dispatched_at.replace(tzinfo=timezone.utc)
                if dispatched_at >= self._recovery_started_at:
                    # This row was created after the current scheduler loop
                    # started. Its confirmation task owns the dispatch; using
                    # the previous terminal state here can complete a fresh
                    # job before the printer has entered PREPARE/RUNNING.
                    continue

            printer_status = printer_manager.get_status(item.printer_id) if item.printer_id is not None else None
            dispatch_subtask_id = str(item.dispatch_subtask_id).strip() if item.dispatch_subtask_id else None
            telemetry_status = _queue_status_from_dispatch_telemetry(printer_status, dispatch_subtask_id)

            # A print can reach FINISH or FAILED while Grove Control is down.
            # BambuMQTT intentionally ignores a terminal state on its first
            # post-restart update because it cannot safely attribute arbitrary
            # historical printer work. This row has the submission id persisted
            # before its command was sent, so it is the narrow exception: replay
            # the normal completion path only when telemetry confirms it is this
            # exact dispatch. Otherwise the stale timeout below remains the
            # conservative manual-review boundary.
            terminal_status = getattr(printer_status, "state", None) if printer_status else None
            if telemetry_status in ("completed", "failed"):
                # Commit the terminal observation before starting the normal
                # completion side effects. A process stop after this point must
                # not turn a printer-confirmed terminal job back into a retry.
                item.status = telemetry_status
                item.completed_at = now
                changed = True
                filename = getattr(printer_status, "gcode_file", None)
                if not filename and item.archive_id is not None:
                    archive = await db.get(PrintArchive, item.archive_id)
                    filename = archive.filename if archive else None
                raw_data = dict(getattr(printer_status, "raw_data", None) or {})
                # Use the id we just matched rather than an incomplete terminal
                # push (some firmwares send subtask_id=0 at FINISH/FAILED).
                raw_data["subtask_id"] = dispatch_subtask_id
                terminal_dispatches.append(
                    (
                        item.id,
                        item.printer_id,
                        {
                            "status": telemetry_status,
                            "filename": filename or f"queue-dispatch-{item.id}",
                            "subtask_name": "",
                            "subtask_id": dispatch_subtask_id,
                            "raw_data": raw_data,
                            "_reconciled": True,
                            "_recovered_dispatch": True,
                        },
                    )
                )
                logger.info(
                    "Recovered terminal queue dispatch %s from %s telemetry",
                    item.id,
                    terminal_status,
                )
                continue

            if telemetry_status == "printing":
                item.status = "printing"
                item.started_at = now
                item.error_message = None
                changed = True
                promoted_ids.append(item.id)
                logger.info("Recovered dispatched queue item %s as printer-confirmed printing", item.id)
                continue

            dispatched_at = item.dispatched_at
            if dispatched_at is not None:
                if dispatched_at.tzinfo is None:
                    dispatched_at = dispatched_at.replace(tzinfo=timezone.utc)
                is_stale = dispatched_at.timestamp() <= stale_before
            else:
                # Rows from an interrupted upgrade have no attempt timestamp;
                # surface them for manual review immediately.
                is_stale = True
            if is_stale:
                if item.error_message != _DISPATCH_REVIEW_MESSAGE:
                    item.error_message = _DISPATCH_REVIEW_MESSAGE
                    changed = True
                    logger.warning(
                        "Holding stale unconfirmed queue dispatch %s for manual review (printer state=%s)",
                        item.id,
                        terminal_status,
                    )

        if changed:
            await db.commit()
        for queue_item_id in promoted_ids:
            spawn_background_task(
                self._publish_queue_job_started(queue_item_id),
                name=f"publish-recovered-queue-start-{queue_item_id}",
            )
        for queue_item_id, printer_id, completion_data in terminal_dispatches:
            if queue_item_id in self._terminal_dispatch_recoveries:
                continue
            self._terminal_dispatch_recoveries.add(queue_item_id)
            spawn_background_task(
                self._complete_recovered_dispatch(queue_item_id, printer_id, completion_data),
                name=f"complete-recovered-queue-dispatch-{queue_item_id}",
            )

    async def _complete_recovered_dispatch(self, queue_item_id: int, printer_id: int, completion_data: dict) -> None:
        """Finish a terminal dispatch without delaying unrelated queue checks."""
        try:
            from backend.app.main import on_print_complete

            await on_print_complete(printer_id, completion_data)
        finally:
            self._terminal_dispatch_recoveries.discard(queue_item_id)

    async def _check_heat_soaks(self, db: AsyncSession) -> set[int]:
        ready = await self._heat_soak.check(db)
        for item_id in ready:
            spawn_background_task(self._dispatch_after_heat_soak(item_id), name=f"heat-soak-dispatch-{item_id}")
        return set((await db.scalars(select(Printer.id).where(Printer.heat_soak_shutdown_pending.is_(True)))).all())

    async def check_queue(self) -> bool:
        """Check for prints ready to start and report whether to tick quickly."""
        async with async_session() as db:
            shutdown_printers = await self._check_heat_soaks(db)
            await self._recover_stale_dispatches(db)

            held = await is_queue_held(db)
            if held:
                await self._tidy_held_jobs(db)

            # Get all pending items, ordered by printer and position
            result = await db.execute(
                select(PrintQueueItem)
                .where(PrintQueueItem.status == "pending")
                .where(PrintQueueItem.dispatching_at.is_(None))
                .options(
                    selectinload(PrintQueueItem.archive),
                    # The folder tells dispatch whether the File is in
                    # Temporary Files (#237) without another query.
                    selectinload(PrintQueueItem.library_file).selectinload(LibraryFile.folder),
                    selectinload(PrintQueueItem.printer),
                    # Cross-model candidates (#671), plus each candidate's file
                    # for the same cross-model gate. Lazy-loading either would
                    # raise in async.
                    selectinload(PrintQueueItem.variants).selectinload(PrintQueueVariant.library_file),
                )
                .order_by(PrintQueueItem.printer_id, PrintQueueItem.position)
            )
            items = list(result.scalars().all())
            original_printer_ids = {item.id: item.printer_id for item in items}

            # Upload workers leave rows pending until they establish the
            # durable dispatch reservation. Exclude those rows so a fast tick
            # cannot send the same file twice.
            if self._inflight:
                items = [item for item in items if item.id not in self._inflight]

            # Read plate-clear setting once per queue check
            require_plate_clear = await self._get_bool_setting(db, "require_plate_clear", default=True)

            busy_result = await db.execute(
                select(PrintQueueItem.printer_id)
                .where(PrintQueueItem.status.in_(("preheating", "dispatching", "printing")))
                .where(PrintQueueItem.printer_id.is_not(None))
            )
            busy_printers: set[int] = {pid for (pid,) in busy_result.all() if pid is not None}

            busy_printers.update(shutdown_printers)

            # The durable status does not change until the upload completes;
            # reserve each worker's printer in memory for the same interval.
            busy_printers.update(pid for _task, pid in self._inflight.values() if pid is not None)

            async def run_scheduled_drying_check() -> None:
                # A few lightweight scheduler tests provide a finite async
                # execute side effect rather than a real session. Treat an
                # exhausted mock as "no scheduled work" so this optional queue
                # feature cannot mask the queue behavior under test; a real
                # AsyncSession never raises this.
                try:
                    await self._check_scheduled_dryings(db)
                except StopAsyncIteration:
                    logger.debug("Scheduled drying check had no further mocked database results")

            await run_scheduled_drying_check()

            if held:
                # Nothing is assigned, skipped, powered on or uploaded while held.
                await self._check_auto_drying(db, items, busy_printers, require_plate_clear=require_plate_clear)
                return bool(self._inflight)

            if not items:
                # No dispatchable items — still check auto-drying, but do not
                # dry a printer whose upload is about to start printing.
                await self._check_auto_drying(db, [], busy_printers, require_plate_clear=require_plate_clear)
                return bool(self._inflight)

            logger.info(
                "Queue check: found %d pending items: %s",
                len(items),
                [(i.id, i.printer_id, i.archive_id, i.library_file_id) for i in items],
            )

            upload_limit = max(
                1,
                min(
                    MAX_QUEUE_CONCURRENT_UPLOADS,
                    await self._get_int_setting(
                        db,
                        "queue_max_concurrent_uploads",
                        default=DEFAULT_QUEUE_MAX_CONCURRENT_UPLOADS,
                    ),
                ),
            )
            available_slots = max(0, upload_limit - len(self._inflight))
            pool_waiting_reason = f"{_UPLOAD_POOL_WAITING_PREFIX} ({len(self._inflight)} of {upload_limit} in use)"

            # Seed busy_printers with printers that already have an active or
            # unconfirmed-dispatch item. _is_printer_idle() alone is not sufficient
            # as a dispatch gate —
            # on H2D / P1 series the MQTT state transition from IDLE to RUNNING can
            # lag several seconds behind the print command, so the next check_queue
            # tick still sees IDLE and would double-dispatch onto the same printer.
            # Without this guard, two pending items targeting the same printer
            # (e.g. a batch with quantity>1) both end up on the same printer —
            # surfaced via the "BUG: Multiple queue items" warning in on_print_complete.

            # Home Assistant printer interlocks are an independent availability
            # signal. Keep them out of busy_printers because that set is also
            # used by auto-drying to mean "currently printing"; an idle printer
            # with an open enclosure must not be treated as mid-print drying.
            interlocked: dict[int, str] = {}
            try:
                interlocked = await ha_sensor_manager.blocked_printers(db)
            except Exception as e:
                # A failed HA lookup is fail-open: the integration must not
                # stop the entire queue when HA itself is unavailable.
                logger.warning("Home Assistant interlock check failed: %s", e)
                interlocked = {}

            # Log skip reasons once per queue check (not per item)
            skip_reasons: dict[str, int] = {}

            # Selection is synchronous; the actual upload/session work is
            # launched after all queue decisions have been committed.
            dispatch_ids: list[int] = []
            waiting_reason_changed = False

            # A File in Temporary Files (#237), or a legacy direct upload, may
            # be removed by its dispatch. Do not let two concurrent workers
            # archive/delete the same row; a second job sharing the source
            # waits one tick, by which time the first has decided whether
            # the File is still needed. Ordinary library prints only read
            # the row and may still fan out.
            dispatch_libs: set[int] = set()
            consumed_libs: set[int] = set()

            def _consumes_library_row(candidate: PrintQueueItem) -> bool:
                if candidate.cleanup_library_after_dispatch:
                    return True
                return is_temporary_file(getattr(candidate, "library_file", None))

            def _library_row_conflict(candidate: PrintQueueItem) -> bool:
                library_id = candidate.library_file_id
                if library_id is None:
                    return False
                if _consumes_library_row(candidate):
                    return library_id in dispatch_libs
                return library_id in consumed_libs

            def _claim_library_row(candidate: PrintQueueItem) -> None:
                library_id = candidate.library_file_id
                if library_id is None:
                    return
                dispatch_libs.add(library_id)
                if _consumes_library_row(candidate):
                    consumed_libs.add(library_id)

            for item in items:
                # Check scheduled time first (scheduled_time is stored in UTC from ISO string)
                if item.scheduled_time:
                    sched = item.scheduled_time
                    if sched.tzinfo is None:
                        sched = sched.replace(tzinfo=timezone.utc)
                    if sched > datetime.now(timezone.utc):
                        skip_reasons["scheduled_future"] = skip_reasons.get("scheduled_future", 0) + 1
                        # A postponed job is waiting for its time, not for a
                        # printer. Drop a self-resolving reason written before
                        # it was postponed (for example "Busy: P1S - 1"), which
                        # this skip would otherwise leave frozen on the card.
                        # A reason that needs a person (missing filament, say)
                        # is still true, so it stays.
                        if item.waiting_reason and not waiting_reason_needs_action(item.waiting_reason):
                            item.waiting_reason = None
                            await db.commit()
                        continue

                # Skip items that require manual start
                if item.manual_start:
                    skip_reasons["manual_start"] = skip_reasons.get("manual_start", 0) + 1
                    continue

                if item.printer_id:
                    sliced_for_model = _sliced_for_model(item.archive, item.library_file)
                    waiting_reason = _incompatible_sliced_model_reason(sliced_for_model, item.printer)
                    if waiting_reason:
                        if item.waiting_reason != waiting_reason:
                            item.waiting_reason = waiting_reason
                            await db.commit()
                        skip_reasons["sliced_model_mismatch"] = skip_reasons.get("sliced_model_mismatch", 0) + 1
                        continue
                    if item.waiting_reason and item.waiting_reason.startswith("Incompatible sliced file:"):
                        item.waiting_reason = None
                        await db.commit()

                    if await self._apply_nozzle_hold(db, item):
                        skip_reasons["nozzle_not_available"] = skip_reasons.get("nozzle_not_available", 0) + 1
                        continue

                    interlock_reason = interlocked.get(item.printer_id)
                    if interlock_reason:
                        waiting_reason = f"Waiting on {interlock_reason}"
                        if item.waiting_reason != waiting_reason:
                            item.waiting_reason = waiting_reason
                            await db.commit()
                        skip_reasons["sensor_interlock"] = skip_reasons.get("sensor_interlock", 0) + 1
                        continue

                    # Only clear a reason previously written by this
                    # interlock. Preserve unrelated queue explanations such
                    # as filament shortages and drying holds for the gates
                    # below to maintain.
                    cleared_sensor_interlock_reason = bool(
                        item.waiting_reason and item.waiting_reason.startswith("Waiting on ")
                    )
                    if cleared_sensor_interlock_reason:
                        item.waiting_reason = None
                        await db.commit()

                    # Specific printer assignment (existing behavior)
                    printer_name = item.printer.name if item.printer else f"printer {item.printer_id}"
                    if item.printer_id in busy_printers:
                        if not cleared_sensor_interlock_reason:
                            item.waiting_reason = f"{PRINTER_RESERVATION_PREFIX} on {printer_name}"
                            await db.commit()
                        continue

                    # Check if printer is idle
                    printer_idle = self._is_printer_idle(item.printer_id, require_plate_clear)
                    printer_connected = printer_manager.is_connected(item.printer_id)

                    # If printer not connected, try to power on via smart plug
                    if not printer_connected:
                        plugs = await self._get_smart_plugs(db, item.printer_id)
                        auto_on_plugs = [p for p in plugs if p.auto_on and p.enabled]
                        if auto_on_plugs:
                            # Each boot can take minutes, so the hold may have been set since the pass began.
                            if await is_queue_held(db):
                                break
                            logger.info("Printer %s offline, attempting to power on via smart plug(s)", item.printer_id)
                            # Power on using the plug that actually feeds the printer,
                            # and wait for that plug to boot it (#2629).
                            primary_plug = self._pick_power_plug(auto_on_plugs)
                            powered_on = await self._power_on_and_wait(primary_plug, item.printer_id, db)
                            if powered_on:
                                # Also turn on any remaining auto_on plugs (e.g., filter)
                                for extra_plug in [p for p in auto_on_plugs if p.id != primary_plug.id]:
                                    try:
                                        service = await smart_plug_manager.get_service_for_plug(extra_plug, db)
                                        await service.turn_on(extra_plug)
                                        logger.info(
                                            "Also powered on plug '%s' for printer %s", extra_plug.name, item.printer_id
                                        )
                                    except Exception as e:
                                        logger.warning("Failed to power on extra plug '%s': %s", extra_plug.name, e)
                                printer_connected = True
                                printer_idle = self._is_printer_idle(item.printer_id, require_plate_clear)
                            else:
                                logger.warning("Could not power on printer %s via smart plug", item.printer_id)
                                busy_printers.add(item.printer_id)
                                continue
                        else:
                            # No plug or auto_on disabled
                            busy_printers.add(item.printer_id)
                            continue

                    # Check if printer is idle (busy with another print)
                    if not printer_idle:
                        if not cleared_sensor_interlock_reason:
                            item.waiting_reason = f"{PRINTER_RESERVATION_PREFIX} on {printer_name}"
                        busy_printers.add(item.printer_id)
                        await db.commit()
                        continue

                    # Check condition (previous print success)
                    if item.require_previous_success:
                        if not await self._check_previous_success(db, item):
                            item.status = "skipped"
                            item.error_message = "Previous print failed or was aborted"
                            item.completed_at = datetime.now(timezone.utc)
                            await db.commit()
                            logger.info("Skipped queue item %s - previous print failed", item.id)

                            # Send notification
                            job_name = await self._get_job_name(db, item)
                            printer = await self._get_printer(db, item.printer_id)
                            await notification_service.on_queue_job_skipped(
                                job_name=job_name,
                                printer_id=item.printer_id,
                                printer_name=printer.name if printer else "Unknown",
                                reason="Previous print failed or was aborted",
                                db=db,
                            )
                            continue

                    # Printer-targeted jobs get the same fit check as model-assigned
                    # jobs: every slot needs a tray that passes its checks, or the
                    # job waits with a message naming what is missing.
                    if not await self._apply_fit(db, item, item.printer_id):
                        continue

                    # Filament-deficit pre-dispatch check (#1496). If the
                    # assigned spool can't satisfy any required slot grams,
                    # promote the item to manual_start so the user must
                    # acknowledge via the ▶ button (which re-checks live).
                    if await self._block_on_filament_deficit(db, item):
                        continue

                    # Apply drying policy only after every other dispatch gate
                    # has passed. Drying is orthogonal to gcode state (often
                    # still IDLE), so this uses canonical AMS telemetry rather
                    # than scheduler-owned auto-drying bookkeeping.
                    if not await self._prepare_drying_for_dispatch(db, item, item.printer_id):
                        busy_printers.add(item.printer_id)
                        continue

                    if len(dispatch_ids) >= available_slots:
                        if item.waiting_reason != pool_waiting_reason:
                            item.waiting_reason = pool_waiting_reason
                            waiting_reason_changed = True
                        skip_reasons["upload_pool_full"] = skip_reasons.get("upload_pool_full", 0) + 1
                        continue

                    # Cleanup uploads consume their source library row. Hold a
                    # conflicting item for the next pass rather than racing a
                    # delete/unlink against another worker's upload.
                    if _library_row_conflict(item):
                        skip_reasons["library_row_in_use"] = skip_reasons.get("library_row_in_use", 0) + 1
                        busy_printers.add(item.printer_id)
                        continue

                    _claim_library_row(item)
                    if item.waiting_reason and (
                        item.waiting_reason.startswith(PRINTER_RESERVATION_PREFIX)
                        or item.waiting_reason.startswith(_UPLOAD_POOL_WAITING_PREFIX)
                    ):
                        item.waiting_reason = None
                        waiting_reason_changed = True
                    dispatch_ids.append(item.id)
                    busy_printers.add(item.printer_id)

                elif item.target_model or getattr(item, "variants", None):
                    # Model-based assignment - find any idle printer of matching model.
                    # A plain model-based item has exactly one candidate, built from
                    # its own columns. A cross-model item (#671) has one per sliced
                    # variant and takes the first that matches, walking them in the
                    # user's priority order so the pick is reproducible when more
                    # than one printer is free in the same pass.
                    candidates = _candidates_for(item)
                    printer_id = None
                    chosen: _ModelCandidate | None = None
                    per_model_reasons: list[tuple[str | None, str]] = []

                    if not candidates:
                        # Every candidate file has been deleted or trashed out from
                        # under this item. Hold it with something the user can act
                        # on rather than letting it look dispatchable forever.
                        per_model_reasons.append(
                            (
                                item.target_model,
                                "Every file for this job has been deleted — add a file back or remove the item",
                            )
                        )

                    for candidate in candidates:
                        # The candidate's slots: its 3MF with the queue item's per-slot settings
                        candidate_slots = await job_slots(
                            db,
                            archive_id=candidate.archive_id,
                            library_file_id=candidate.library_file_id,
                            plate_id=candidate.plate_id,
                            filament_overrides=candidate.filament_overrides,
                        )

                        # Cross-model safety gate (#2578): never hand a 3MF sliced
                        # for an incompatible model to a printer, no matter how the
                        # row got into the DB (old rows, direct API writes). Held
                        # as pending with an actionable waiting_reason — the user
                        # fixes it by editing the item's target model.
                        if not is_gcode_compatible(candidate.sliced_for, candidate.target_model):
                            per_model_reasons.append(
                                (
                                    candidate.target_model,
                                    f"File was sliced for {candidate.sliced_for}, which is not compatible with "
                                    f"{candidate.target_model} — edit the item and fix its target model",
                                )
                            )
                            skip_reasons["sliced_model_mismatch"] = skip_reasons.get("sliced_model_mismatch", 0) + 1
                            continue

                        # No slots means the file cannot be read and nothing is stored: never
                        # hand such a job to a printer unverified.
                        if not candidate_slots:
                            per_model_reasons.append((candidate.target_model, no_slots_reason(candidate_slots)))
                            continue

                        match_id, match_reason = await self._find_idle_printer_for_model(
                            db,
                            candidate.target_model,
                            busy_printers | set(interlocked),
                            item.target_location,
                            job_slots=candidate_slots,
                            require_plate_clear=require_plate_clear,
                            sliced_nozzle=candidate.sliced_nozzle,
                        )
                        if match_id:
                            printer_id = match_id
                            chosen = candidate
                            break
                        per_model_reasons.append((candidate.target_model, match_reason or ""))

                    waiting_reason = None if printer_id else _collapse_waiting_reasons(per_model_reasons)

                    # Fold the winning variant's file and settings onto the item
                    # before anything else looks at them — the guards below and
                    # every step of the dispatch read the item's own columns.
                    if chosen is not None:
                        self._resolve_variant(item, chosen)

                    # Update waiting_reason if changed and send notification when first waiting
                    if item.waiting_reason != waiting_reason:
                        was_waiting = item.waiting_reason is not None
                        item.waiting_reason = waiting_reason
                        await db.commit()

                        # Send waiting notification only when transitioning to waiting state
                        # and the reason requires user action (not just "all printers busy")
                        if waiting_reason and not was_waiting and not self._is_busy_only(waiting_reason):
                            job_name = await self._get_job_name(db, item)
                            await notification_service.on_queue_job_waiting(
                                job_name=job_name,
                                target_model=_candidate_model_label(candidates) or item.target_model,
                                waiting_reason=waiting_reason,
                                db=db,
                            )

                    if printer_id:
                        if len(dispatch_ids) >= available_slots:
                            if item.waiting_reason != pool_waiting_reason:
                                item.waiting_reason = pool_waiting_reason
                                waiting_reason_changed = True
                            skip_reasons["upload_pool_full"] = skip_reasons.get("upload_pool_full", 0) + 1
                            continue

                        # Check against the candidate printer before assigning it to the item.
                        if item.require_previous_success:
                            if not await self._check_previous_success(db, item, printer_id=printer_id):
                                item.status = "skipped"
                                item.error_message = "Previous print failed or was aborted"
                                item.completed_at = datetime.now(timezone.utc)
                                await db.commit()
                                logger.info("Skipped queue item %s - previous print failed", item.id)

                                # Send notification
                                job_name = await self._get_job_name(db, item)
                                printer = await self._get_printer(db, printer_id)
                                await notification_service.on_queue_job_skipped(
                                    job_name=job_name,
                                    printer_id=printer_id,
                                    printer_name=printer.name if printer else "Unknown",
                                    reason="Previous print failed or was aborted",
                                    db=db,
                                )
                                continue

                        # Re-read under a write lock before assigning a model job.
                        # A different scheduler may already have reserved this row.
                        if getattr(item, "chamber_heat_soak", False) is True:
                            item = await lock_queue_item(db, item.id)
                            if not item or item.status != "pending":
                                await db.rollback()
                                continue

                        # Assign printer and start - clear waiting reason
                        item.printer_id = printer_id
                        item.waiting_reason = None
                        logger.info("Model-based assignment: queue item %s assigned to printer %s", item.id, printer_id)

                        # Send assignment notification
                        job_name = await self._get_job_name(db, item)
                        printer = await self._get_printer(db, printer_id)
                        await notification_service.on_queue_job_assigned(
                            job_name=job_name,
                            printer_id=printer_id,
                            printer_name=printer.name if printer else "Unknown",
                            target_model=item.target_model,
                            db=db,
                        )

                        # Re-check the fit on the chosen printer.
                        if not await self._apply_fit(db, item, printer_id):
                            continue

                        # Filament-deficit pre-dispatch check (#1496).
                        if await self._block_on_filament_deficit(db, item):
                            continue

                        if not await self._prepare_drying_for_dispatch(db, item, printer_id):
                            busy_printers.add(printer_id)
                            continue

                        if _library_row_conflict(item):
                            skip_reasons["library_row_in_use"] = skip_reasons.get("library_row_in_use", 0) + 1
                            continue

                        _claim_library_row(item)
                        dispatch_ids.append(item.id)
                        busy_printers.add(printer_id)

            # Log summary of skip reasons (helps diagnose why queue items aren't starting)
            if skip_reasons:
                logger.info("Queue skip summary: %s", skip_reasons)
            if busy_printers:
                # Log why each printer was busy (first time it was checked)
                for pid in busy_printers:
                    state = printer_manager.get_status(pid)
                    connected = printer_manager.is_connected(pid)
                    awaiting = printer_manager.is_awaiting_plate_clear(pid)
                    state_name = state.state if state else "NO_STATUS"
                    logger.info(
                        "Queue: printer %d not available — connected=%s, state=%s, awaiting_plate_clear=%s",
                        pid,
                        connected,
                        state_name,
                        awaiting,
                    )

            # Persist model-to-printer assignments and waiting explanations
            # before workers open their own sessions. This also releases the
            # scheduler's connection during slow FTP transfers.
            assignment_changed = any(item.printer_id != original_printer_ids.get(item.id) for item in items)
            if dispatch_ids or assignment_changed or waiting_reason_changed:
                await db.commit()

            if dispatch_ids:
                item_printers = {item.id: item.printer_id for item in items}
                self._launch_uploads(dispatch_ids, item_printers, upload_limit)
                # Give newly-created workers one turn to acquire their own
                # sessions and reach the first I/O await. The scheduler still
                # returns without waiting for uploads to finish.
                await asyncio.sleep(0)

            # Auto-drying: start drying on idle printers that have no pending queue items
            await self._check_auto_drying(db, items, busy_printers, require_plate_clear=require_plate_clear)

            # Keep checking quickly while workers are active or work was selected
            # but deferred by a full pool.
            return bool(dispatch_ids) or bool(self._inflight)

    async def _tidy_held_jobs(self, db: AsyncSession) -> None:
        """Leave waiting jobs accurate while the queue is held.

        An "any printer of this model" job that did not start gives up its printer, or releasing
        the hold would leave it waiting for that one. Reasons that resolve by themselves (a busy
        printer, say) are cleared because nothing updates them; ones that need a person stay.
        """
        waiting = await db.scalars(
            select(PrintQueueItem)
            .where(PrintQueueItem.status == "pending")
            .where(PrintQueueItem.dispatching_at.is_(None))
        )
        for item in waiting:
            if item.target_model:
                item.printer_id = None
            if item.waiting_reason and not waiting_reason_needs_action(item.waiting_reason):
                item.waiting_reason = None
        await db.commit()

    async def _hold_for_fit(self, db: AsyncSession, item: PrintQueueItem, reason: str) -> None:
        """Write a fit hold, returning a model-assigned item to the pool on a nozzle hold."""
        to_pool = _returns_to_pool(item, reason) and item.printer_id is not None
        if item.waiting_reason != reason or to_pool:
            item.waiting_reason = reason
            if to_pool:
                item.printer_id = None
            await db.commit()

    async def _apply_nozzle_hold(self, db: AsyncSession, item: PrintQueueItem) -> bool:
        """The nozzle step of the fit check, run before the busy, offline and interlock gates.

        A nozzle that is not fitted does not depend on what the printer is doing, so the hold shows
        at once, a busy printer does not hide it, and nothing is powered on for a job that cannot
        fit. ``check_fit`` runs the same step again later with the material.
        """
        reason = nozzle_hold_reason(
            sliced_nozzle_diameter(item.archive, item.library_file), printer_manager.get_status(item.printer_id)
        )
        if reason:
            await self._hold_for_fit(db, item, reason)
            return True
        if item.waiting_reason and item.waiting_reason.startswith(NOZZLE_UNAVAILABLE_PREFIX):
            item.waiting_reason = None
            await db.commit()
        return False

    async def _apply_fit(self, db: AsyncSession, item: PrintQueueItem, printer_id: int) -> bool:
        """Check that the printer can give every slot a tray. False (and held) when it cannot.

        Compatibility only: nothing is assigned here, dispatch picks the trays. A fit hold (nozzle,
        material, requirements) is set or cleared; any other waiting reason (drying, busy)
        belongs to its own gate.
        """
        reason = await check_fit(
            db,
            printer_id,
            await self._item_slots(db, item),
            sliced_nozzle_diameter(getattr(item, "archive", None), getattr(item, "library_file", None)),
        )
        if reason:
            await self._hold_for_fit(db, item, reason)
            logger.info("Queue item %s waits on printer %s: %s", item.id, printer_id, reason)
            return False
        if is_fit_reason(item.waiting_reason):
            item.waiting_reason = None
            await db.commit()
        return True

    def _launch_uploads(
        self,
        item_ids: list[int],
        item_printers: dict[int, int | None],
        limit: int,
    ) -> None:
        """Launch independent queue workers into the bounded upload pool.

        Each worker owns its database session. The pool is refillable across
        scheduler ticks, so a slow printer cannot hold an unused slot hostage
        while other printers wait, and a worker failure cannot cancel siblings.
        """
        occupied_printers = {printer_id for _task, printer_id in self._inflight.values() if printer_id is not None}
        candidates: list[int] = []
        reserved_printers = set(occupied_printers)
        for item_id in item_ids:
            if item_id in self._inflight:
                continue
            printer_id = item_printers.get(item_id)
            if printer_id is not None and printer_id in reserved_printers:
                logger.info(
                    "Queue item %s waiting for printer reservation %s; another dispatch is active",
                    item_id,
                    printer_id,
                )
                continue
            if printer_id is not None:
                reserved_printers.add(printer_id)
            candidates.append(item_id)

        free = max(0, limit - len(self._inflight))
        if free <= 0:
            logger.info(
                "Upload pool full (%d/%d in flight); deferring %d queue item(s)",
                len(self._inflight),
                limit,
                len(candidates),
            )
            return

        for item_id in candidates[:free]:

            async def _run_dispatch(
                selected_item_id: int = item_id,
                selected_printer_id: int | None = item_printers.get(item_id),
            ) -> None:
                await self._dispatch_one(selected_item_id, selected_printer_id)

            task = spawn_background_task(
                _run_dispatch(),
                name=f"queue-upload-{item_id}",
            )
            self._inflight[item_id] = (task, item_printers.get(item_id))
            task.add_done_callback(lambda _task, queue_item_id=item_id: self._inflight.pop(queue_item_id, None))

        if len(candidates) > free:
            logger.info(
                "Upload pool launched %d/%d queue item(s); %d remain pending for the next tick",
                free,
                len(candidates),
                len(candidates) - free,
            )

    async def _dispatch_one(self, item_id: int, selected_printer_id: int | None = None) -> None:
        """Run one upload/dispatch with an isolated session."""
        async with async_session() as item_db:
            if not await self._claim_for_dispatch(item_db, item_id, selected_printer_id):
                logger.info(
                    "Queue item %s is no longer claimable for dispatch; skipping",
                    item_id,
                )
                return
            try:
                item = await item_db.get(PrintQueueItem, item_id)
                if not item:
                    logger.info("Queue item %s vanished after dispatch claim", item_id)
                    return
                current_task = asyncio.current_task()
                if current_task is not None and item_id in self._inflight:
                    # The queue row may have been edited in the tiny window
                    # between selection and the durable claim. Keep the
                    # in-memory printer reservation aligned with the row the
                    # worker actually loaded.
                    self._inflight[item_id] = (current_task, item.printer_id)
                await self._start_print(item_db, item)
            finally:
                await self._clear_dispatch_claim(item_db, item_id)
                from backend.app.core.websocket import ws_manager

                await ws_manager.send_queue_work_changed()

    async def _claim_for_dispatch(
        self,
        db: AsyncSession,
        item_id: int,
        selected_printer_id: int | None = None,
    ) -> bool:
        """Atomically claim a pending row without accepting reassignment races."""
        claim = (
            update(PrintQueueItem)
            .where(PrintQueueItem.id == item_id)
            .where(PrintQueueItem.status == "pending")
            .where(PrintQueueItem.dispatching_at.is_(None))
            .where(queue_not_held())
        )
        if selected_printer_id is not None:
            claim = claim.where(PrintQueueItem.printer_id == selected_printer_id)
        result = await db.execute(claim.values(dispatching_at=datetime.now(timezone.utc)))
        await db.commit()
        return result.rowcount > 0

    async def _clear_dispatch_claim(self, db: AsyncSession, item_id: int) -> None:
        """Release a worker claim without changing the queue lifecycle state."""
        try:
            await db.execute(update(PrintQueueItem).where(PrintQueueItem.id == item_id).values(dispatching_at=None))
            await db.commit()
        except Exception:
            logger.exception("Failed to clear dispatch claim for queue item %s", item_id)

    async def _find_idle_printer_for_model(
        self,
        db: AsyncSession,
        model: str,
        exclude_ids: set[int],
        target_location: str | None = None,
        job_slots: list[JobSlot] | None = None,
        require_plate_clear: bool = True,
        sliced_nozzle: float | None = None,
    ) -> tuple[int | None, str | None]:
        """Find an idle, connected printer matching the model with compatible filaments.

        Args:
            db: Database session
            model: Printer model to match (e.g., "X1C", "P1S")
            exclude_ids: Printer IDs to exclude (already busy)
            target_location: Optional location filter. If provided, only printers in this location are considered.
            job_slots: The job's filament slots with their per-slot checks. A printer is only
                       eligible when every slot can be given a tray. The caller holds a job that
                       has no slots before asking.
            sliced_nozzle: The nozzle diameter the job was sliced for. A printer without it is not
                           eligible; the nozzle is reported only when no printer of the model has it.

        Returns:
            Tuple of (printer_id, waiting_reason):
            - (printer_id, None) if a matching printer was found
            - (None, reason) if no printer is available, with explanation
        """
        # Normalize model name and use case-insensitive matching
        normalized_model = normalize_printer_model(model) or model
        query = (
            select(Printer)
            .where(func.lower(Printer.model) == normalized_model.lower())
            .where(Printer.is_active == True)  # noqa: E712
        )

        # Add location filter if specified
        if target_location:
            query = query.where(Printer.location == target_location)

        result = await db.execute(query)
        printers = list(result.scalars().all())

        location_suffix = f" in {target_location}" if target_location else ""
        if not printers:
            return None, f"No active {normalized_model} printers{location_suffix} configured"

        # Track reasons for skipping printers
        printers_busy = []
        printers_offline = []
        missing_slots: dict[int, tuple[JobSlot, bool]] = {}  # slot_id -> (slot, show nozzle side)
        nozzle_reason: str | None = None
        wrong_nozzle_count = 0

        def lacks_slots(printer_id: int) -> bool:
            unmatched = unmatched_slots(printer_id, job_slots)
            missing_slots.update({slot.slot_id: (slot, show_nozzle) for slot, show_nozzle in unmatched})
            return bool(unmatched)

        for printer in printers:
            # A printer without the sliced nozzle never fits, busy or not.
            if printer_nozzle_reason := nozzle_hold_reason(sliced_nozzle, printer_manager.get_status(printer.id)):
                nozzle_reason = printer_nozzle_reason
                wrong_nozzle_count += 1
                continue

            # A printer that is busy or claimed still has its loaded filament checked, so the
            # job reports a filament nobody has rather than plain "Busy".
            if printer.id in exclude_ids:
                if lacks_slots(printer.id):
                    continue
                printers_busy.append(printer.name)
                continue

            is_connected = printer_manager.is_connected(printer.id)
            is_idle = self._is_printer_idle(printer.id, require_plate_clear) if is_connected else False

            if not is_connected:
                printers_offline.append(printer.name)
                continue

            if not is_idle:
                if lacks_slots(printer.id):
                    continue
                printers_busy.append(printer.name)
                continue

            if job_slots:
                if lacks_slots(printer.id):
                    logger.debug("Skipping printer %s (%s) - no tray for every slot", printer.id, printer.name)
                    continue

            return printer.id, None

        # The nozzle is only worth reporting when no printer of the model can take the job;
        # otherwise the ordinary busy or filament reasons apply.
        if nozzle_reason and wrong_nozzle_count == len(printers):
            return None, nozzle_reason

        # Build waiting reason from what we found
        reasons = []
        if printers_busy:
            # A matching printer that is only busy: the job starts by itself once it is free,
            # so say "Busy" rather than naming a filament that is already loaded somewhere.
            reasons.append(f"{BUSY_PREFIX} {', '.join(printers_busy)}")
        elif missing_slots:
            reasons.append(fit_reason(list(missing_slots.values())))
        if printers_offline:
            reasons.append(f"Offline: {', '.join(printers_offline)}")

        return None, " | ".join(reasons) if reasons else f"No available {model} printers{location_suffix}"

    @staticmethod
    def _is_busy_only(waiting_reason: str) -> bool:
        """Check if the waiting reason only contains 'Busy' entries.

        When all matching printers are simply busy printing, the queued job
        will start automatically once a printer finishes — no user action
        is required, so we skip the notification.
        """
        parts = [p.strip() for p in waiting_reason.split(" | ")]
        return all(p.startswith(BUSY_PREFIX) for p in parts)

    def _resolve_variant(self, item: PrintQueueItem, candidate: _ModelCandidate) -> None:
        """Fold the winning candidate's file and settings onto the queue row (#671).

        This is the whole trick that keeps cross-model items cheap: the many-to-many
        never escapes the selection loop. By the time the pass commits, the row
        looks exactly like an ordinary single-file model-based item, so the upload,
        archive creation, expected-print registration, print history and reprint
        paths need no knowledge that variants exist.

        No-ops for a non-variant candidate, which is already the item's own columns.

        Safe to run and re-run: the item's file columns are only ever *read* when it
        has no variants, so an item that gets resolved and then skipped (library-row
        conflict, previous-print gate) is simply resolved again on the next pass.
        """
        variant = candidate.variant
        if variant is None:
            return

        item.library_file_id = variant.library_file_id
        item.library_file = variant.library_file
        # The dispatcher checks archive_id first and would print that instead of
        # the file we just picked. Creation refuses to combine the two, so this
        # only ever fires on a hand-written row — clear it rather than silently
        # dispatch something the matcher never considered.
        item.archive_id = None
        item.archive = None

        item.target_model = variant.target_model
        item.plate_id = variant.plate_id
        item.nozzle_mapping = variant.nozzle_mapping
        item.filament_overrides = variant.filament_overrides
        if variant.print_time_seconds is not None:
            # The row carried the shortest candidate's estimate so the Timeline had
            # something before a printer was known; now that one is chosen, record what is
            # actually going to run so history and the ETA agree with reality.
            item.print_time_seconds = variant.print_time_seconds

    async def _item_slots(self, db: AsyncSession, item: PrintQueueItem) -> list[JobSlot]:
        return await job_slots(
            db,
            archive_id=item.archive_id,
            library_file_id=item.library_file_id,
            plate_id=item.plate_id,
            filament_overrides=item.filament_overrides,
        )

    def _is_printer_idle(self, printer_id: int, require_plate_clear: bool = True) -> bool:
        """Check if a printer is connected and idle."""
        if not printer_manager.is_connected(printer_id):
            logger.debug("Printer %d: not connected", printer_id)
            return False

        state = printer_manager.get_status(printer_id)
        if not state:
            logger.debug("Printer %d: no status available", printer_id)
            return False

        # Plate-clear gate: if the printer finished/failed a previous print and the user
        # hasn't acknowledged the plate was cleared, the queue must not dispatch the next
        # job — even if the printer currently reports IDLE. After Auto Off cycles the
        # printer, it boots back into IDLE with no memory of the previous finish; without
        # the persisted awaiting flag we'd bypass the confirmation prompt (#961).
        if require_plate_clear and printer_manager.is_awaiting_plate_clear(printer_id):
            logger.debug(
                "Printer %d: not idle — awaiting plate-clear acknowledgment (state=%s)",
                printer_id,
                state.state,
            )
            return False

        idle = state.state in ("IDLE", "FINISH", "FAILED")
        if not idle:
            logger.debug("Printer %d: not idle — state=%s", printer_id, state.state)
        return idle

    @staticmethod
    def _active_drying_ams_ids_from_state(state) -> tuple[int, ...]:
        """Return AMS ids whose live telemetry reports an active dry cycle."""
        raw_data = getattr(state, "raw_data", None)
        if not isinstance(raw_data, dict):
            return ()
        ams_list = raw_data.get("ams") or []
        if not isinstance(ams_list, list):
            return ()

        active_ids: set[int] = set()
        for ams_data in ams_list:
            if not isinstance(ams_data, dict):
                continue
            try:
                dry_time = int(ams_data.get("dry_time") or 0)
                ams_id = int(ams_data.get("id", 0))
            except (TypeError, ValueError):
                continue
            if dry_time > 0:
                active_ids.add(ams_id)
        return tuple(sorted(active_ids))

    def _active_drying_ams_ids(self, printer_id: int) -> tuple[int, ...]:
        """Read canonical drying state directly from the printer status cache."""
        state = printer_manager.get_status(printer_id)
        return self._active_drying_ams_ids_from_state(state) if state else ()

    async def _prepare_drying_for_dispatch(
        self,
        db: AsyncSession,
        item: PrintQueueItem,
        printer_id: int,
        *,
        active_ams_ids: tuple[int, ...] | None = None,
        release_dispatch_reservation: bool = False,
    ) -> bool:
        """Apply a queue item's drying policy before any print command is sent.

        Returns True only when live telemetry reports no active AMS drying.
        With the default policy, stop commands are retried on each scheduler
        tick until the printer confirms ``dry_time == 0``. The opt-in wait
        policy leaves all active cycles untouched. When a final command-boundary
        check discovers drying after the durable dispatch reservation was
        created, ``release_dispatch_reservation`` returns the item to pending in
        the same commit that records its drying waiting reason. A caller can
        supply the active ids from its own just-in-time telemetry read so an
        observed drying cycle cannot disappear between the gate and policy.
        """
        if active_ams_ids is None:
            active_ams_ids = self._active_drying_ams_ids(printer_id)
        if not active_ams_ids:
            if item.waiting_reason in _DRYING_WAITING_MESSAGES:
                item.waiting_reason = None
                await db.commit()
            return True

        wait_for_natural_completion = bool(getattr(item, "wait_for_drying_complete", False))
        if wait_for_natural_completion:
            waiting_reason = _WAITING_FOR_DRYING_MESSAGE
        else:
            stopped = await self._stop_drying(printer_id)
            waiting_reason = _STOPPING_DRYING_MESSAGE if stopped else _DRYING_STOP_FAILED_MESSAGE

        needs_commit = False
        if release_dispatch_reservation:
            item.status = "pending"
            item.dispatched_at = None
            item.dispatch_subtask_id = None
            item.dispatched_ams_mapping = None
            item.started_at = None
            item.completed_at = None
            item.error_message = None
            needs_commit = True
        if item.waiting_reason != waiting_reason:
            item.waiting_reason = waiting_reason
            needs_commit = True
        if needs_commit:
            await db.commit()
        logger.info(
            "Queue item %s waiting on printer %s AMS drying (%s; active AMS ids=%s)",
            item.id,
            printer_id,
            "natural completion" if wait_for_natural_completion else "stop requested",
            active_ams_ids,
        )

        return False

    async def _get_setting(self, db: AsyncSession, key: str) -> str | None:
        """Read a setting value from the database."""
        result = await db.execute(select(Settings).where(Settings.key == key))
        setting = result.scalar_one_or_none()
        return setting.value if setting else None

    async def _get_bool_setting(self, db: AsyncSession, key: str, default: bool = False) -> bool:
        """Read a boolean setting from the database."""
        result = await db.execute(select(Settings).where(Settings.key == key))
        setting = result.scalar_one_or_none()
        if setting:
            return setting.value.lower() == "true"
        return default

    async def _get_int_setting(self, db: AsyncSession, key: str, default: int) -> int:
        """Read an integer setting, falling back safely for legacy rows."""
        try:
            value = await self._get_setting(db, key)
        except StopAsyncIteration:
            # A few lightweight scheduler tests provide a finite mocked query
            # sequence from before this optional setting existed. A missing
            # mocked row has the same semantics as an absent persisted row.
            value = None
        try:
            return int(value) if value is not None else default
        except (TypeError, ValueError):
            logger.warning("Invalid integer setting %s=%r; using %s", key, value, default)
            return default

    async def _get_drying_presets(self, db: AsyncSession) -> dict[str, dict[str, int]]:
        """Get drying presets (user-configured or built-in defaults)."""
        result = await db.execute(select(Settings).where(Settings.key == "drying_presets"))
        setting = result.scalar_one_or_none()
        if setting and setting.value:
            try:
                presets = json.loads(setting.value)
                if isinstance(presets, dict) and presets:
                    return presets
            except json.JSONDecodeError:
                pass
        return self.DEFAULT_DRYING_PRESETS

    async def _get_humidity_thresholds(self, db: AsyncSession) -> dict[str, int]:
        """Per-filament humidity thresholds (#1605).

        Returns the user-configured overrides map keyed by normalized filament
        type (uppercase base, e.g. ``PLA``, ``ASA``) plus a ``default`` key for
        unknown / unmapped types. Empty / unset → empty dict, in which case
        callers fall back to ``ams_humidity_fair``.
        """
        result = await db.execute(select(Settings).where(Settings.key == "ams_humidity_thresholds"))
        setting = result.scalar_one_or_none()
        if not setting or not setting.value:
            return {}
        try:
            data = json.loads(setting.value)
        except json.JSONDecodeError:
            return {}
        if not isinstance(data, dict):
            return {}
        out: dict[str, int] = {}
        for key, value in data.items():
            try:
                out[str(key).upper() if key != "default" else "default"] = int(value)
            except (TypeError, ValueError):
                continue
        return out

    @staticmethod
    def resolve_humidity_threshold(trays: list[dict], thresholds: dict[str, int], fallback: int) -> int:
        """Resolve the effective humidity threshold for an AMS unit (#1605).

        For mixed filament types loaded into one AMS, returns the most
        restrictive (lowest) threshold across all loaded tray types — matches
        the conservative-params strategy already used for drying temp/hours.
        Empty / unloaded trays contribute no constraint. Unknown types use the
        ``default`` key, falling through to ``fallback`` (= ``ams_humidity_fair``)
        when no per-type map is configured at all.
        """
        default = thresholds.get("default", fallback)
        if not thresholds:
            return fallback
        candidates: list[int] = []
        for tray in trays:
            tray_type = str(tray.get("tray_type") or "").strip()
            if not tray_type:
                continue
            base_type = tray_type.split()[0].upper()
            candidates.append(thresholds.get(base_type, default))
        if not candidates:
            return default
        return min(candidates)

    def _get_conservative_drying_params(
        self, trays: list[dict], module_type: str, presets: dict[str, dict[str, int]]
    ) -> tuple[int, int, str] | None:
        """Get the most conservative drying params for mixed filament types in an AMS unit.

        Returns (temp, duration_hours, filament_type) or None if no drying-eligible filaments.
        """
        temp_key = module_type if module_type in ("n3f", "n3s") else "n3f"
        hours_key = f"{temp_key}_hours"

        min_temp = None
        max_hours = None
        filament_type = ""

        for tray in trays:
            tray_type = tray.get("tray_type", "")
            if not tray_type:
                continue
            # Normalize filament type for preset lookup (e.g., "PLA Basic" -> "PLA")
            base_type = tray_type.split()[0].upper()
            preset = presets.get(base_type)
            if not preset:
                continue

            temp = preset.get(temp_key, 55)
            hours = preset.get(hours_key, 12)

            # Conservative: lowest temp, longest duration
            if min_temp is None or temp < min_temp:
                min_temp = temp
            if max_hours is None or hours > max_hours:
                max_hours = hours
            if not filament_type:
                filament_type = base_type

        if min_temp is None:
            return None
        return (min_temp, max_hours or 12, filament_type)

    async def _check_auto_drying(
        self,
        db: AsyncSession,
        queue_items: list[PrintQueueItem],
        busy_printers: set[int],
        *,
        require_plate_clear: bool = True,
    ):
        """Start drying on idle printers based on humidity.

        Three modes (can all be enabled independently):
        - queue_drying_enabled: Dry between scheduled queue prints
        - ambient_drying_enabled: Dry any idle printer when humidity is high, regardless of queue
        - print_drying_enabled: Also evaluate printers that are currently printing,
          when model+firmware supports "Print While Drying" (gated by
          supports_drying_while_printing). Drying temperature is capped at
          max(40, preset_temp - 5) to protect spools mid-print.
        """
        queue_drying_enabled = await self._get_bool_setting(db, "queue_drying_enabled")
        ambient_drying_enabled = await self._get_bool_setting(db, "ambient_drying_enabled")
        print_drying_enabled = await self._get_bool_setting(db, "print_drying_enabled")
        if not queue_drying_enabled and not ambient_drying_enabled:
            # Stop active drying on all printers if both features disabled
            if self._drying_in_progress:
                for pid in list(self._drying_in_progress):
                    if pid in self._scheduled_drying_printer_ids:
                        continue
                    logger.info("Auto-drying: printer %d — stopping, auto-drying disabled", pid)
                    await self._stop_drying(pid)
            return

        # Update drying state from printer status (handles backend restart)
        self._sync_drying_state()

        # Find printers with scheduled items (for queue drying mode)
        printers_with_scheduled: set[int] = set()
        printers_with_items: set[int] = set()
        for item in queue_items:
            if item.printer_id:
                printers_with_items.add(item.printer_id)
                if item.scheduled_time and not item.manual_start:
                    printers_with_scheduled.add(item.printer_id)

        # If only queue mode is on and no printers have scheduled items, stop drying
        # (but skip this short-circuit when print_drying_enabled is on — busy printers
        # may still be eligible for mid-print drying regardless of queue state).
        if not ambient_drying_enabled and not printers_with_scheduled and not print_drying_enabled:
            for pid in list(self._drying_in_progress):
                if pid in self._scheduled_drying_printer_ids:
                    continue
                logger.info("Auto-drying: printer %d — stopping, no scheduled prints in queue", pid)
                await self._stop_drying(pid)
            return

        # Get humidity threshold (global fallback)
        result = await db.execute(select(Settings).where(Settings.key == "ams_humidity_fair"))
        setting = result.scalar_one_or_none()
        global_humidity_threshold = int(setting.value) if setting else 60

        # Per-filament humidity threshold overrides (#1605). Empty → fall back
        # to the global threshold for every AMS unit.
        per_type_thresholds = await self._get_humidity_thresholds(db)

        # Get drying presets
        presets = await self._get_drying_presets(db)

        # Determine if drying should be skipped for printers with pending items
        block_for_drying = await self._get_bool_setting(db, "queue_drying_block")

        # Get all active printers
        all_printers = await db.execute(select(Printer).where(Printer.is_active.is_(True)))
        for printer in all_printers.scalars():
            pid = printer.id

            if pid in self._scheduled_drying_printer_ids:
                continue

            # Resolve model+firmware up front — needed to decide whether this printer
            # qualifies for mid-print drying (busy printer on capable hardware).
            state = printer_manager.get_status(pid)
            if not state:
                logger.debug("Auto-drying: printer %d skipped — no state", pid)
                continue
            if getattr(state, "preheating", False) is True or printer.heat_soak_shutdown_pending is True:
                continue
            model = printer_manager.get_model(pid)
            firmware = state.firmware_version

            mid_print = (
                pid in busy_printers and print_drying_enabled and supports_drying_while_printing(model, firmware)
            )

            if pid in busy_printers and not mid_print:
                logger.debug("Auto-drying: printer %d skipped — busy", pid)
                continue

            if not mid_print:
                # In queue-only mode, only dry printers that have scheduled prints
                if not ambient_drying_enabled and pid not in printers_with_scheduled:
                    if self._drying_in_progress.get(pid):
                        logger.info("Auto-drying: printer %d — stopping, no scheduled prints for this printer", pid)
                        await self._stop_drying(pid)
                    logger.debug("Auto-drying: printer %d skipped — no scheduled prints", pid)
                    continue
                # When block mode is on, don't START new drying on printers with pending items.
                # But allow already-drying printers through so humidity auto-stop logic still runs.
                if block_for_drying and pid in printers_with_items and not self._drying_in_progress.get(pid):
                    logger.debug("Auto-drying: printer %d skipped — has pending items (block mode)", pid)
                    continue
            if not printer_manager.is_connected(pid):
                logger.debug("Auto-drying: printer %d skipped — not connected", pid)
                continue
            if not mid_print and not self._is_printer_idle(pid, require_plate_clear):
                logger.debug("Auto-drying: printer %d skipped — not idle", pid)
                continue

            # Check drying capability. For mid-print path, supports_drying_while_printing
            # was already verified when computing mid_print above.
            if not mid_print and not supports_drying(model, firmware):
                logger.debug("Auto-drying: printer %d skipped — model %s does not support drying", pid, model)
                continue

            # Check each AMS unit from raw_data
            ams_list = state.raw_data.get("ams", [])
            logger.debug("Auto-drying: printer %d — checking %d AMS units", pid, len(ams_list))
            for ams_data in ams_list:
                module_type = str(ams_data.get("module_type") or "")
                ams_id = int(ams_data.get("id", 0))
                # Only n3f/n3s support drying
                if module_type not in ("n3f", "n3s"):
                    logger.debug("Auto-drying: printer %d AMS %d skipped — module_type=%s", pid, ams_id, module_type)
                    continue

                # Resolve per-filament humidity threshold for this AMS unit (#1605).
                # Most-restrictive of all loaded tray types; falls back to the
                # global threshold when no overrides are configured.
                trays = ams_data.get("tray", []) or []
                humidity_threshold = self.resolve_humidity_threshold(
                    trays, per_type_thresholds, global_humidity_threshold
                )

                dry_time = int(ams_data.get("dry_time") or 0)

                # Read humidity — prefer humidity_raw (actual %) over humidity (index 1-5)
                humidity = None
                h_raw = ams_data.get("humidity_raw")
                if h_raw is not None:
                    try:
                        humidity = int(h_raw)
                    except (ValueError, TypeError):
                        pass
                if humidity is None:
                    h_idx = ams_data.get("humidity")
                    if h_idx is not None:
                        try:
                            humidity = int(h_idx)
                        except (ValueError, TypeError):
                            pass
                # Already drying — let it run to its configured duration (#1892).
                #
                # We deliberately do NOT stop drying from a humidity re-check here.
                # Relative humidity drops steeply in heated air, so the AMS sensor
                # reads ~15-20% within minutes of the dryer starting even while the
                # filament is still saturated. A humidity-based early-stop therefore
                # always fires at the minimum-time floor, truncating both user-started
                # manual cycles and Bambuddy's own preset-duration dries to ~30 min.
                # The firmware stops when the configured duration elapses; scheduling
                # stops (print takes priority, queue no longer needs drying) are
                # handled separately via _stop_drying().
                if dry_time > 0:
                    if pid not in self._drying_in_progress:
                        # Drying we didn't start (manual or from before restart) —
                        # track it so scheduling stops still apply; never auto-stop it.
                        self._drying_in_progress[pid] = time.monotonic()
                    logger.debug(
                        "Auto-drying: printer %d AMS %d — drying (%dm left, humidity %s%%), letting it run",
                        pid,
                        ams_id,
                        dry_time,
                        humidity,
                    )
                    continue

                # Humidity below threshold — no need to start drying
                if humidity is None or humidity <= humidity_threshold:
                    logger.debug(
                        "Auto-drying: printer %d AMS %d skipped — humidity %s <= threshold %d",
                        pid,
                        ams_id,
                        humidity,
                        humidity_threshold,
                    )
                    continue

                # Check cannot-dry reasons (power constraints etc.)
                sf_reasons = ams_data.get("dry_sf_reason", [])
                if sf_reasons:
                    logger.debug(
                        "Auto-drying: printer %d AMS %d skipped — cannot dry reasons: %s",
                        pid,
                        ams_id,
                        sf_reasons,
                    )
                    continue

                # Get conservative drying params for mixed filaments
                params = self._get_conservative_drying_params(trays, module_type, presets)
                if not params:
                    logger.debug(
                        "Auto-drying: printer %d AMS %d skipped — no drying-eligible filaments in trays", pid, ams_id
                    )
                    continue

                temp, duration_hours, filament_type = params

                # Mid-print drying: cap drying temperature to protect spools (Bambu warns
                # "drying temperature must not exceed the filament's softening temperature"
                # for Print While Drying). Floor at 40 degC — below that the dryer is
                # ineffective and firmware will reject anyway.
                if mid_print:
                    temp = max(40, temp - 5)

                # Start drying
                logger.info(
                    "Auto-drying: printer %d AMS %d — humidity %d%% > threshold %d%%, "
                    "starting %s drying at %d°C for %dh%s",
                    pid,
                    ams_id,
                    humidity,
                    humidity_threshold,
                    filament_type,
                    temp,
                    duration_hours,
                    " (mid-print)" if mid_print else "",
                )
                success = printer_manager.send_drying_command(
                    pid, ams_id, temp, duration_hours, mode=1, filament=filament_type
                )
                if success:
                    self._drying_in_progress[pid] = time.monotonic()

    def _sync_drying_state(self):
        """Sync in-memory drying state with actual printer status.

        Handles backend restart — if a printer is drying but we don't know about it,
        update our state. If we think it's drying but it's not, clear it.
        """
        to_remove = []
        for pid in self._drying_in_progress:
            state = printer_manager.get_status(pid)
            if not state:
                to_remove.append(pid)
                continue
            # Check if any AMS unit is still drying
            ams_list = state.raw_data.get("ams", [])
            any_drying = any(int(a.get("dry_time") or 0) > 0 for a in ams_list)
            if not any_drying:
                to_remove.append(pid)
        for pid in to_remove:
            self._drying_in_progress.pop(pid, None)

    async def _stop_drying(self, printer_id: int) -> bool:
        """Stop all live drying cycles; return whether every command was queued."""
        active_ams_ids = self._active_drying_ams_ids(printer_id)
        if not active_ams_ids:
            self._drying_in_progress.pop(printer_id, None)
            return True

        all_sent = True
        for ams_id in active_ams_ids:
            logger.info(
                "Drying: stopping drying on printer %d AMS %d — print takes priority",
                printer_id,
                ams_id,
            )
            if not printer_manager.send_drying_command(printer_id, ams_id, 0, 0, mode=0):
                all_sent = False
                logger.warning(
                    "Could not queue drying stop for printer %d AMS %d",
                    printer_id,
                    ams_id,
                )
        self._drying_in_progress.pop(printer_id, None)
        return all_sent

    # Scheduled manual drying (#71) -------------------------------------

    SCHEDULED_DRYING_GRACE_SECONDS = 120
    SCHEDULED_DRYING_COMPLETE_FRACTION = 0.9

    async def _check_scheduled_dryings(self, db: AsyncSession) -> None:
        """Dispatch due scheduled drying runs and reconcile running rows."""
        now = utcnow_naive()
        monotonic_now = time.monotonic()
        if (
            self._last_scheduled_drying_prune is None
            or monotonic_now - self._last_scheduled_drying_prune >= SCHEDULED_DRYING_PRUNE_INTERVAL_SECONDS
        ):
            self._last_scheduled_drying_prune = monotonic_now
            await db.execute(
                delete(ScheduledDrying).where(
                    ScheduledDrying.status.in_(("completed", "cancelled", "failed")),
                    ScheduledDrying.completed_at.is_not(None),
                    ScheduledDrying.completed_at < now - timedelta(days=SCHEDULED_DRYING_RETENTION_DAYS),
                )
            )

        result = await db.execute(
            select(ScheduledDrying)
            .where(ScheduledDrying.status.in_(("pending", "running")))
            .order_by(ScheduledDrying.start_after.asc().nullsfirst(), ScheduledDrying.id.asc())
        )
        rows = list(result.scalars().all())
        previously_running = self._scheduled_drying_printer_ids
        self._scheduled_drying_printer_ids = {row.printer_id for row in rows if row.status == "running"}
        running_printer_ids = set(self._scheduled_drying_printer_ids)

        printer_ids = {row.printer_id for row in rows}
        printers_by_id: dict[int, Printer] = {}
        if printer_ids:
            printer_result = await db.execute(select(Printer).where(Printer.id.in_(printer_ids)))
            printers_by_id = {printer.id: printer for printer in printer_result.scalars()}

        for row in rows:
            if row.status == "running":
                self._update_running_scheduled_drying(row, now)
                continue
            if row.start_after is not None and row.start_after > now:
                continue

            state = printer_manager.get_status(row.printer_id)
            if not state:
                row.waiting_reason = "printer_offline"
                continue

            printer = printers_by_id.get(row.printer_id)
            unsupported = drying_preflight.check_drying_supported(
                printer.model if printer else None, state.firmware_version
            )
            if unsupported:
                row.status = "failed"
                row.error_message = unsupported
                row.completed_at = now
                continue
            if self._drying_in_progress.get(row.printer_id) or row.printer_id in running_printer_ids:
                row.waiting_reason = "already_drying"
                continue
            if not self._is_printer_idle(row.printer_id, require_plate_clear=False):
                row.waiting_reason = "printer_busy"
                continue

            target = drying_preflight.find_ams_unit(state, row.ams_id)
            if target is None:
                row.waiting_reason = "ams_not_found"
                continue
            blocking = drying_preflight.blocking_reason_codes(target)
            if blocking:
                row.waiting_reason = drying_preflight.waiting_reason_for_codes(blocking)
                continue

            filament = drying_preflight.resolve_filament(target, row.filament)
            success = printer_manager.send_drying_command(
                row.printer_id,
                row.ams_id,
                row.temp,
                row.duration_hours,
                mode=1,
                filament=filament,
                rotate_tray=row.rotate_tray,
            )
            if success:
                row.status = "running"
                row.started_at = now
                row.waiting_reason = None
                row.filament = filament
                self._drying_in_progress[row.printer_id] = time.monotonic()
                self._scheduled_drying_printer_ids.add(row.printer_id)
                running_printer_ids.add(row.printer_id)
            else:
                row.waiting_reason = "printer_offline"

        self._scheduled_drying_printer_ids = {row.printer_id for row in rows if row.status == "running"}
        for printer_id in (previously_running | running_printer_ids) - self._scheduled_drying_printer_ids:
            self._drying_in_progress.pop(printer_id, None)
        await db.commit()

    def _update_running_scheduled_drying(self, row: ScheduledDrying, now: datetime) -> None:
        """Mark a running schedule complete, cancelled, or ready to retry."""
        if row.started_at is None:
            row.started_at = now
            return
        elapsed = (now - row.started_at).total_seconds()
        if elapsed < self.SCHEDULED_DRYING_GRACE_SECONDS:
            return
        state = printer_manager.get_status(row.printer_id)
        if not state:
            return
        target = drying_preflight.find_ams_unit(state, row.ams_id)
        if target is None:
            # A missing AMS entry is not the same thing as a completed cycle:
            # status payloads can be partial while the printer reconnects.
            # Keep the row running until we have telemetry for its target.
            row.waiting_reason = "ams_not_found"
            return
        try:
            dry_time = int(target.get("dry_time") or 0)
        except (TypeError, ValueError):
            # Do not turn malformed telemetry into a terminal state either.
            row.waiting_reason = "ams_not_found"
            return
        row.waiting_reason = None
        if dry_time > 0:
            return
        if elapsed >= row.duration_hours * 3600 * self.SCHEDULED_DRYING_COMPLETE_FRACTION:
            row.status = "completed"
            row.completed_at = now
        elif not self._is_printer_idle(row.printer_id, require_plate_clear=False):
            row.status = "pending"
            row.started_at = None
            row.waiting_reason = "interrupted"
        else:
            row.status = "cancelled"
            row.completed_at = now

    async def _get_smart_plugs(self, db: AsyncSession, printer_id: int) -> list[SmartPlug]:
        """Get all smart plugs associated with a printer."""
        result = await db.execute(select(SmartPlug).where(SmartPlug.printer_id == printer_id))
        return list(result.scalars().all())

    @staticmethod
    def _pick_power_plug(auto_on_plugs: list[SmartPlug]) -> SmartPlug:
        """Pick the auto-on plug that actually feeds the printer (#2629)."""
        for plug in auto_on_plugs:
            if plug.controls_printer_power:
                return plug
        # Preserve the pre-#2629 fallback for legacy rows with no flag.
        return auto_on_plugs[0]

    async def _power_on_and_wait(self, plug: SmartPlug, printer_id: int, db: AsyncSession) -> bool:
        """Turn on smart plug and wait for printer to connect.

        Returns True if printer connected successfully within timeout.
        """
        # Get the appropriate service for the plug type (Tasmota or Home Assistant)
        service = await smart_plug_manager.get_service_for_plug(plug, db)

        # Check current plug state
        status = await service.get_status(plug)
        if not status.get("reachable"):
            logger.warning("Smart plug '%s' is not reachable", plug.name)
            return False

        # Turn on if not already on
        if status.get("state") != "ON":
            success = await service.turn_on(plug)
            if not success:
                logger.warning("Failed to turn on smart plug '%s'", plug.name)
                return False
            logger.info("Powered on smart plug '%s' for printer %s", plug.name, printer_id)

        # Get printer from database for connection
        result = await db.execute(select(Printer).where(Printer.id == printer_id))
        printer = result.scalar_one_or_none()
        if not printer:
            logger.error("Printer %s not found in database", printer_id)
            return False

        # Wait for printer to boot (give it some time before trying to connect)
        logger.info("Waiting 30s for printer %s to boot...", printer_id)
        await asyncio.sleep(30)

        # Try to connect to the printer periodically
        elapsed = 30  # Already waited 30s
        while elapsed < self._power_on_wait_time:
            # Try to connect
            logger.info("Attempting to connect to printer %s...", printer_id)
            try:
                connected = await printer_manager.connect_printer(printer)
                if connected:
                    logger.info("Printer %s connected after %ss", printer_id, elapsed)
                    # Give it a moment to stabilize and get status
                    await asyncio.sleep(5)
                    return True
            except Exception as e:
                logger.debug("Connection attempt failed: %s", e)

            await asyncio.sleep(self._power_on_check_interval)
            elapsed += self._power_on_check_interval
            logger.debug("Waiting for printer %s to connect... (%ss)", printer_id, elapsed)

        logger.warning("Printer %s did not connect within %ss after power on", printer_id, self._power_on_wait_time)
        return False

    async def _check_previous_success(
        self, db: AsyncSession, item: PrintQueueItem, *, printer_id: int | None = None
    ) -> bool:
        """Check if the previous print on this printer succeeded.

        A user-cancelled predecessor is treated as neutral — `cancelled` is a
        deliberate action, not a failure, so subsequent items should still
        dispatch (#1667). `skipped` is excluded from the lookback entirely:
        a skip isn't an actual print attempt, so it must not gate downstream
        items — counting it as a failed predecessor was the cascade bug that
        let a single cancellation block 18 items over 3 days for the reporter.
        Only `failed` and `aborted` — real print-attempt failures — block.

        Failures with `gate_acknowledged=True` (set by the per-printer Resume
        action — #1818) are also excluded from the lookback so the user can
        clear the gate after fixing the physical issue without having to
        re-queue every downstream job.
        """
        result = await db.execute(
            select(PrintQueueItem)
            .where(PrintQueueItem.printer_id == (printer_id if printer_id is not None else item.printer_id))
            .where(PrintQueueItem.id != item.id)
            .where(PrintQueueItem.status.in_(["completed", "failed", "cancelled", "aborted"]))
            .where(PrintQueueItem.gate_acknowledged == False)  # noqa: E712
            .order_by(PrintQueueItem.completed_at.desc())
            .limit(1)
        )
        prev_item = result.scalar_one_or_none()

        # If no previous item, assume success (first in queue)
        if not prev_item:
            return True

        return prev_item.status in ("completed", "cancelled")

    async def _power_off_if_needed(self, db: AsyncSession, item: PrintQueueItem):
        """Schedule power-off if the queue item enabled auto_off_after.

        Delegates to the smart-plug manager so the off honours each plug's
        configured strategy (time delay or temperature threshold), is cancelled
        if the printer starts printing again, and never cuts power on a loaded
        print (#1890). Previously this hardcoded a 50°C / 600s cooldown wait and
        powered off on the timeout regardless of print state.
        """
        if not item.auto_off_after:
            return
        try:
            await smart_plug_manager.schedule_off_after_queue_job(item.printer_id, db)
        except Exception as e:
            logger.warning("Auto-off: Failed to schedule power-off for printer %s: %s", item.printer_id, e)

    async def _get_job_name(self, db: AsyncSession, item: PrintQueueItem) -> str:
        """Get a human-readable name for a queue item."""
        if item.archive_id:
            result = await db.execute(select(PrintArchive).where(PrintArchive.id == item.archive_id))
            archive = result.scalar_one_or_none()
            if archive:
                return archive.filename.replace(".gcode.3mf", "").replace(".3mf", "")
        if item.library_file_id:
            result = await db.execute(LibraryFile.active().where(LibraryFile.id == item.library_file_id))
            library_file = result.scalar_one_or_none()
            if library_file:
                return library_file.filename.replace(".gcode.3mf", "").replace(".3mf", "")
        # A cross-model item (#671) holds no file of its own until a printer is
        # picked, so name it after its first candidate — otherwise every waiting
        # notification for one reads "Job #12". Queried rather than read off
        # item.variants because callers outside the selection loop have not
        # eager-loaded them, and a lazy load raises in async.
        first_variant_name = (
            await db.execute(
                select(LibraryFile.filename)
                .join(PrintQueueVariant, PrintQueueVariant.library_file_id == LibraryFile.id)
                .where(PrintQueueVariant.queue_item_id == item.id)
                .order_by(PrintQueueVariant.position, PrintQueueVariant.id)
                .limit(1)
            )
        ).scalar_one_or_none()
        if first_variant_name:
            return first_variant_name.replace(".gcode.3mf", "").replace(".3mf", "")
        return f"Job #{item.id}"

    async def _get_printer(self, db: AsyncSession, printer_id: int) -> Printer | None:
        """Get printer by ID."""
        result = await db.execute(select(Printer).where(Printer.id == printer_id))
        return result.scalar_one_or_none()

    async def _block_on_filament_deficit(
        self,
        db: AsyncSession,
        item: PrintQueueItem,
    ) -> bool:
        """Promote the item to manual_start when the assigned spool is short (#1496).

        Returns True when this dispatch attempt was blocked, False when the
        item is clear to start. A previously-flagged item whose spool has
        since been swapped to one with enough material clears the flag here
        so the next scheduler tick dispatches it.
        """
        # User has explicitly acknowledged the deficit ("Print Anyway") —
        # don't re-flag, don't even compute. Without this short-circuit the
        # scheduler bounces between "user said anyway" (route clears
        # manual_start) and "scheduler re-blocked" (this method re-flags it
        # on identical spool state) (#1698-followup).
        if item.skip_filament_check:
            # #1762 diagnostic: surface the short-circuit at INFO so a
            # future "Print Anyway didn't work" report (e.g. issue #1762
            # comment 3) has actionable evidence in the support bundle
            # without needing DEBUG enabled.
            logger.info(
                "Queue item %s honouring user's Print Anyway acknowledgement — skipping deficit check",
                item.id,
            )
            return False

        try:
            # The queue stores no tray assignment; the deficit is checked against the trays
            # dispatch would pick right now.
            mapping, _ = await assign_trays(db, item.printer_id, await self._item_slots(db, item))
            deficit = await compute_deficit_for_queue_item(db, item, mapping=mapping or [])
        except Exception as e:
            # Never let a flaky deficit check wedge the queue — log and let
            # dispatch proceed. The PrintModal-side check still runs on the
            # manual paths.
            logger.warning("Filament deficit check failed for item %s: %s", item.id, e)
            return False

        if deficit:
            item.filament_short = True
            item.manual_start = True
            await db.commit()
            job_name = await self._get_job_name(db, item)
            printer = await self._get_printer(db, item.printer_id) if item.printer_id else None
            logger.info(
                "Queue item %s blocked on filament deficit (%d slot(s)) — promoted to manual_start",
                item.id,
                len(deficit),
            )
            try:
                await notification_service.on_queue_job_waiting(
                    job_name=job_name,
                    target_model=(printer.model if printer else "") or "",
                    waiting_reason="filament_short",
                    db=db,
                )
            except Exception as e:
                logger.debug("filament_short notification failed for item %s: %s", item.id, e)
            return True

        # No deficit — clear any stale flag from a previous tick.
        if item.filament_short:
            item.filament_short = False
            await db.commit()
        return False

    async def _propagate_owner_to_printer_manager(self, db: AsyncSession, item: PrintQueueItem) -> None:
        """Hand the queue item's owner to printer_manager so the
        print-complete callback can credit the user in PrintLogEntry (#1670).

        No-ops when the item has no `created_by_id` or the referenced user
        row is missing (e.g. user deleted between queue-add and dispatch —
        in that case the print log row falls back to the existing un-credited
        behaviour rather than crashing the dispatch).
        """
        if not item.created_by_id:
            return
        from backend.app.models.user import User

        owner = await db.get(User, item.created_by_id)
        if owner:
            printer_manager.set_current_print_user(item.printer_id, owner.id, owner.username)

    async def _dispatch_after_heat_soak(self, item_id: int):
        async with async_session() as db:
            item = await lock_queue_item(db, item_id)
            if not item or item.status != "dispatching" or item.preheat_owner != self._heat_soak.owner:
                await db.rollback()
                return
            # Consume the handoff exactly once before yielding to file preparation.
            item.preheat_owner = None
            await db.commit()
            try:
                await self._start_print(db, item, heat_soak_complete=True)
            finally:
                # Any failure/defer before project_file must turn the heaters off.
                await db.rollback()
                item = await lock_queue_item(db, item_id)
                if (
                    item
                    and item.status not in ("printing", "completed")
                    and (item.status != "dispatching" or not item.dispatch_subtask_id)
                ):
                    await abort_heat_soak(
                        db,
                        item,
                        item.error_message or "Heat-soak dispatch interrupted; retry required",
                        status="cancelled" if item.status == "cancelled" else "pending",
                        hold=is_fit_reason(item.waiting_reason),
                    )

    async def _consume_library_file(self, db: AsyncSession, item: PrintQueueItem) -> list[Path]:
        """Delete the row of a source file this job uses up, in the caller's transaction.

        Temporary Files (#237) are removed once no other live job needs them; Archive already
        holds its own copy. Called only when the job is reserved for printing, so one that is
        held, deferred or failed keeps its file. Returns the paths to unlink after the commit.
        """
        if not item.library_file_id:
            return []
        library_file = await db.scalar(
            LibraryFile.active().options(selectinload(LibraryFile.folder)).where(LibraryFile.id == item.library_file_id)
        )
        if not library_file or not await should_remove_after_dispatch(db, item, library_file):
            return []
        paths = []
        for raw in (library_file.file_path, library_file.thumbnail_path):
            if raw:
                path = Path(raw)
                paths.append(
                    path if path.is_absolute() else settings.base_dir / raw
                )  # SEC-PATH-OK: from our own DB row
        item.library_file_id = None
        await db.delete(library_file)
        return paths

    async def _start_print(self, db: AsyncSession, item: PrintQueueItem, *, heat_soak_complete: bool = False):
        """Dispatch ``item``, leaving no Archive entry behind if it did not get as far as a job."""
        item_id = item.id
        try:
            await self._upload_and_start(db, item, heat_soak_complete=heat_soak_complete)
        except BaseException:
            # Never let a later commit keep a half-made reservation.
            await db.rollback()
            raise
        finally:
            archive_id = self._new_archives.pop(item_id, None)
            if archive_id is not None:
                await self._discard_unlinked_archive(db, archive_id)

    async def _discard_unlinked_archive(self, db: AsyncSession, archive_id: int) -> None:
        """Delete an archive no queue item was linked to (the dispatch was held or deferred)."""
        from backend.app.services.archive import ArchiveService

        try:
            linked = await db.scalar(select(PrintQueueItem.id).where(PrintQueueItem.archive_id == archive_id).limit(1))
            if linked is None:
                await ArchiveService(db).delete_archive(archive_id)
        except Exception as e:
            await db.rollback()
            logger.warning("Could not remove unused archive %s: %s", archive_id, e)

    async def _upload_and_start(self, db: AsyncSession, item: PrintQueueItem, *, heat_soak_complete: bool):
        """Upload file and start print for a queue item.

        Supports two sources:
        - archive_id: Print from an existing archive
        - library_file_id: Print from a library file (file manager)
        """
        logger.info("Starting queue item %s", item.id)

        if getattr(item, "chamber_heat_soak", False) is True and not heat_soak_complete:
            await self._heat_soak.stage(db, item)
            return

        if heat_soak_complete:
            item = await lock_queue_item(db, item.id)
            if (
                not item
                or item.status != "dispatching"
                or item.preheat_owner is not None
                or item.dispatch_subtask_id is not None
            ):
                await db.rollback()
                return
            # The no-op UPDATE above only establishes ownership of the
            # dispatch handoff. Release that write lock before archive
            # preparation and FTP upload, which can take seconds or minutes.
            # The dispatch boundary below reacquires it immediately before
            # publishing the print command.
            await db.commit()

        # Get printer first (needed for both paths)
        result = await db.execute(select(Printer).where(Printer.id == item.printer_id))
        printer = result.scalar_one_or_none()
        if not printer:
            item.status = "failed"
            item.error_message = "Printer not found"
            item.completed_at = datetime.now(timezone.utc)
            await db.commit()
            logger.error("Queue item %s: Printer %s not found", item.id, item.printer_id)
            await self._power_off_if_needed(db, item)
            return

        # Check printer is connected
        if not printer_manager.is_connected(item.printer_id):
            item.status = "failed"
            item.error_message = "Printer not connected"
            item.completed_at = datetime.now(timezone.utc)
            await db.commit()
            logger.error("Queue item %s: Printer %s not connected", item.id, item.printer_id)
            await self._power_off_if_needed(db, item)
            return

        # Dispatch assigns the trays, from what is loaded right now. The queue only checked that
        # they fit. If a slot has no tray any more (a spool was swapped meanwhile), the job goes
        # back to the queue held with the usual material text: not a failed print.
        ams_mapping, unfit_reason = await assign_trays(
            db,
            item.printer_id,
            await self._item_slots(db, item),
            await job_sliced_nozzle(db, archive_id=item.archive_id, library_file_id=item.library_file_id),
        )
        if unfit_reason:
            await _defer_dispatch(db, item, printer, unfit_reason, heat_soak_complete=heat_soak_complete)
            return

        # Determine source: archive or library file
        archive = None
        library_file = None
        file_path = None
        filename = None

        if item.archive_id:
            # Print from archive
            result = await db.execute(select(PrintArchive).where(PrintArchive.id == item.archive_id))
            archive = result.scalar_one_or_none()
            if not archive:
                item.status = "failed"
                item.error_message = "Archive not found"
                item.completed_at = datetime.now(timezone.utc)
                await db.commit()
                logger.error("Queue item %s: Archive %s not found", item.id, item.archive_id)
                await self._power_off_if_needed(db, item)
                return

            if await _defer_incompatible_dispatch(
                db,
                item,
                printer,
                _sliced_for_model(archive, None),
                heat_soak_complete=heat_soak_complete,
            ):
                return

            file_path = settings.base_dir / archive.file_path
            filename = archive.filename

        elif item.library_file_id:
            # Print from library file (file manager)
            result = await db.execute(
                LibraryFile.active()
                .options(selectinload(LibraryFile.folder))
                .where(LibraryFile.id == item.library_file_id)
            )
            library_file = result.scalar_one_or_none()
            if not library_file:
                item.status = "failed"
                item.error_message = "Library file not found"
                item.completed_at = datetime.now(timezone.utc)
                await db.commit()
                logger.error("Queue item %s: Library file %s not found", item.id, item.library_file_id)
                await self._power_off_if_needed(db, item)
                return

            if await _defer_incompatible_dispatch(
                db,
                item,
                printer,
                _sliced_for_model(None, library_file),
                heat_soak_complete=heat_soak_complete,
            ):
                return

            # Library files store absolute paths
            lib_path = Path(library_file.file_path)
            file_path = lib_path if lib_path.is_absolute() else settings.base_dir / library_file.file_path
            filename = library_file.filename

            # Create archive from library file so usage tracking has access to the 3MF
            queue_item_id = item.id
            try:
                from backend.app.services.archive import ArchiveService

                archive_service = ArchiveService(db)
                archive = await archive_service.archive_print(
                    printer_id=item.printer_id,
                    source_file=file_path,
                    original_filename=filename,
                    created_by_id=item.created_by_id,
                    project_id=item.project_id,
                )
                if archive:
                    self._new_archives[item.id] = archive.id
                    # Linked to the job only once it is reserved or fails: a waiting job with an
                    # archive counts as dispatched, so its library file could be swept or deleted.
                    # A source this job may use up uploads from the archive's copy, so
                    # removing it at reservation cannot disturb the transfer.
                    if is_temporary_file(library_file) or await should_remove_after_dispatch(db, item, library_file):
                        file_path = settings.base_dir / archive.file_path
                        filename = archive.filename
                    logger.info(
                        "Queue item %s: Created archive %s from library file %s",
                        item.id,
                        archive.id,
                        item.library_file_id,
                    )
            except Exception as e:
                logger.warning(
                    "Queue item %s: Failed to create archive from library file: %s",
                    queue_item_id,
                    e,
                    exc_info=True,
                )
                await db.rollback()
                item = await db.get(PrintQueueItem, queue_item_id)
                if item:
                    item.status = "failed"
                    item.error_message = "Failed to create archive from library file"
                    item.completed_at = datetime.now(timezone.utc)
                    await db.commit()
                    await self._power_off_if_needed(db, item)
                return

            if not archive:
                item.status = "failed"
                item.error_message = "Failed to create archive from library file"
                item.completed_at = datetime.now(timezone.utc)
                await db.commit()
                logger.error("Queue item %s: Archive creation from library file returned no archive", item.id)
                await self._power_off_if_needed(db, item)
                return

        else:
            # Neither archive nor library file specified
            item.status = "failed"
            item.error_message = "No source file specified"
            item.completed_at = datetime.now(timezone.utc)
            await db.commit()
            logger.error("Queue item %s: No archive_id or library_file_id specified", item.id)
            await self._power_off_if_needed(db, item)
            return

        # Check file exists on disk
        if not file_path.exists():
            item.status = "failed"
            item.error_message = "Source file not found on disk"
            item.completed_at = datetime.now(timezone.utc)
            await db.commit()
            logger.error("Queue item %s: File not found: %s", item.id, file_path)
            await self._power_off_if_needed(db, item)
            return

        # G-code injection for auto-print systems (#422)
        injected_path = None
        if item.gcode_injection:
            try:
                snippets_raw = await self._get_setting(db, "gcode_snippets")
                if snippets_raw:
                    snippets = json.loads(snippets_raw)
                    model_snippets = snippets.get(printer.model, {})
                    start_gc = (model_snippets.get("start_gcode") or "").strip()
                    end_gc = (model_snippets.get("end_gcode") or "").strip()
                    if start_gc or end_gc:
                        from backend.app.utils.threemf_tools import inject_gcode_into_3mf

                        injected_path = inject_gcode_into_3mf(
                            file_path, item.plate_id or 1, start_gc or None, end_gc or None
                        )
                        if injected_path:
                            file_path = injected_path
                            logger.info("Queue item %s: G-code injected for model %s", item.id, printer.model)
                        else:
                            logger.warning(
                                "Queue item %s: G-code injection returned no result, using original", item.id
                            )
            except Exception as e:
                logger.warning("Queue item %s: G-code injection failed, using original: %s", item.id, e)

        # Upload to root directory (not /cache/) - the start_print command references
        # files by name only (ftp://{filename}), so they must be in the root
        remote_filename = derive_remote_filename(filename)
        remote_path = f"/{remote_filename}"

        # Get FTP retry settings
        ftp_retry_enabled, ftp_retry_count, ftp_retry_delay, ftp_timeout = await get_ftp_retry_settings()

        item_id = item.id
        # A job that has heat soaked has already started, so the hold no longer applies.
        held = not heat_soak_complete and await is_queue_held(db)
        # Never keep a write transaction open across FTP: on SQLite it would lock out
        # cancellation, edits and the queue hold for as long as the transfer takes.
        await db.commit()

        if held:
            if injected_path:
                injected_path.unlink(missing_ok=True)
            return

        logger.info(
            f"Queue item {item.id}: FTP upload starting - printer={printer.name} ({printer.model}), "
            f"ip={printer.ip_address}, file={remote_filename}, local_path={file_path}, "
            f"retry_enabled={ftp_retry_enabled}, retry_count={ftp_retry_count}, timeout={ftp_timeout}"
        )

        cooloff_before = ftps_handshake_cooloff_deadline(printer.ip_address)

        # Delete existing file if present (avoids 553 error on overwrite)
        try:
            logger.debug("Queue item %s: Deleting existing file %s if present...", item.id, remote_path)
            delete_result = await delete_file_async(
                printer.ip_address,
                printer.access_code,
                remote_path,
                socket_timeout=ftp_timeout,
                printer_model=printer.model,
                respect_handshake_cooloff=False,
            )
            logger.debug("Queue item %s: Delete result: %s", item.id, delete_result)
        except Exception as e:
            logger.debug("Queue item %s: Delete failed (may not exist): %s", item.id, e)

        upload_error: str | None = None
        try:
            if ftp_retry_enabled:
                uploaded = await with_ftp_retry(
                    upload_file_async,
                    printer.ip_address,
                    printer.access_code,
                    file_path,
                    remote_path,
                    socket_timeout=ftp_timeout,
                    printer_model=printer.model,
                    respect_handshake_cooloff=False,
                    cooloff_ip=None,
                    max_retries=ftp_retry_count,
                    retry_delay=ftp_retry_delay,
                    operation_name=f"Upload print to {printer.name}",
                )
            else:
                uploaded = await upload_file_async(
                    printer.ip_address,
                    printer.access_code,
                    file_path,
                    remote_path,
                    socket_timeout=ftp_timeout,
                    printer_model=printer.model,
                    respect_handshake_cooloff=False,
                )
        except UploadCancelled as e:
            uploaded = False
            upload_error = (
                "Upload was too slow to finish and was cancelled. The printer's connection could not sustain "
                "the transfer — check its Wi-Fi signal, or move it closer to the access point."
            )
            logger.error("Queue item %s: upload deadline exceeded: %s", item.id, e)
        except Exception as e:
            uploaded = False
            logger.error("Queue item %s: FTP error: %s (type: %s)", item.id, e, type(e).__name__)

        # Clean up injected temp file after upload attempt
        if injected_path and injected_path.exists():
            injected_path.unlink(missing_ok=True)

        if not uploaded:
            cooloff_after = ftps_handshake_cooloff_deadline(printer.ip_address)
            error_msg = upload_error or (
                "The printer's file service did not answer over TLS; the SD card is not involved."
                if cooloff_after is not None and cooloff_after != cooloff_before
                else (
                    "Failed to upload file to printer. Check if SD card is inserted and properly formatted (FAT32/exFAT). "
                    "See server logs for detailed diagnostics."
                )
            )
            item = await lock_queue_item(db, item_id)
            if not item or item.status != ("dispatching" if heat_soak_complete else "pending"):
                await db.rollback()
                return
            item.status = "failed"
            if archive:
                item.archive_id = archive.id
            item.error_message = error_msg
            item.completed_at = datetime.now(timezone.utc)
            await db.commit()
            logger.error(
                f"Queue item {item.id}: FTP upload failed - printer={printer.name}, model={printer.model}, "
                f"ip={printer.ip_address}. Check logs above for storage diagnostics and specific error codes."
            )

            # Send failure notification
            await notification_service.on_queue_job_failed(
                job_name=filename.replace(".gcode.3mf", "").replace(".3mf", ""),
                printer_id=printer.id,
                printer_name=printer.name,
                reason="Failed to upload file to printer",
                db=db,
            )
            await self._power_off_if_needed(db, item)
            return

        # The printer can be retargeted while a long FTP transfer is running.
        # Re-read its model immediately after upload before creating a durable
        # dispatch reservation or sending project_file.
        await db.refresh(printer, attribute_names=["model"])
        # The printer's nozzles can change during the transfer too.
        sliced_nozzle = sliced_nozzle_diameter(archive, library_file)
        # Read the status only when there is a size to compare: most jobs carry none after upload.
        nozzle_reason = (
            nozzle_hold_reason(sliced_nozzle, printer_manager.get_status(item.printer_id)) if sliced_nozzle else None
        )
        if nozzle_reason:
            await _defer_dispatch(
                db,
                item,
                printer,
                nozzle_reason,
                heat_soak_complete=heat_soak_complete,
                remote_path=remote_path,
                ftp_timeout=ftp_timeout,
            )
            return
        if await _defer_incompatible_dispatch(
            db,
            item,
            printer,
            _sliced_for_model(archive, library_file),
            heat_soak_complete=heat_soak_complete,
            remote_path=remote_path,
            ftp_timeout=ftp_timeout,
        ):
            return

        # Re-check at the final dispatch boundary. Drying may have started
        # after the scheduler selected this printer or while the FTP upload
        # was in progress. Never create a durable dispatch reservation until
        # telemetry confirms every dryer is off.
        if not await self._prepare_drying_for_dispatch(db, item, item.printer_id):
            logger.info(
                "Queue item %s: dispatch deferred because printer %s is drying",
                item.id,
                item.printer_id,
            )
            return

        if heat_soak_complete:
            item = await lock_queue_item(db, item.id)
            if not item or item.status != "dispatching" or not printer_manager.is_connected(item.printer_id):
                await db.rollback()
                return

        # Propagate the queue item's owner into printer_manager so the
        # print-complete callback can credit the user in the PrintLogEntry
        # (#1670). `created_by_id` is set either at queue-add time (UI-added
        # items) or when the user clicks the manual-start button.
        await self._propagate_owner_to_printer_manager(db, item)

        # Persist the command-sent-but-unconfirmed state before publishing MQTT.
        # This prevents a restart from silently retrying a command that may have
        # landed, without claiming the printer is already printing.
        # Keep the same bounded numeric submission id in the row and MQTT
        # command so a terminal event remains attributable after restart.
        dispatch_subtask_id = str(int(time.time() * 1000) % 2_147_483_647 or 1)
        # Stored with the claim so usage attribution can still rank the dispatched mapping
        # above the live MQTT one after a restart.
        dispatched_mapping_json = json.dumps(ams_mapping) if ams_mapping else None
        now_utc = datetime.now(timezone.utc)
        claim_timestamp = item.dispatching_at
        if heat_soak_complete or claim_timestamp is None:
            # Heat-soak handoffs already reserve the row as ``dispatching``.
            # The no-claim path preserves direct unit-test callers; normal
            # scheduler workers always enter through _dispatch_one above.
            item.status = "dispatching"
            if archive:
                item.archive_id = archive.id
            item.dispatched_at = now_utc
            item.dispatch_subtask_id = dispatch_subtask_id
            item.dispatched_ams_mapping = dispatched_mapping_json
            item.started_at = None
            item.error_message = None
            try:
                consumed_paths = await self._consume_library_file(db, item)
                await db.commit()
            except IntegrityError:
                await db.rollback()
                logger.info(
                    "Queue item %s was not dispatched because printer %s was reserved concurrently",
                    item.id,
                    item.printer_id,
                )
                return
        else:
            try:
                cas = await db.execute(
                    update(PrintQueueItem)
                    .where(PrintQueueItem.id == item.id)
                    .where(PrintQueueItem.status == "pending")
                    .where(PrintQueueItem.dispatching_at == claim_timestamp)
                    .where(queue_not_held())
                    .values(
                        status="dispatching",
                        archive_id=archive.id if archive else item.archive_id,
                        dispatched_at=now_utc,
                        dispatch_subtask_id=dispatch_subtask_id,
                        dispatched_ams_mapping=dispatched_mapping_json,
                        started_at=None,
                        error_message=None,
                    )
                )
                consumed_paths = await self._consume_library_file(db, item) if cas.rowcount else []
                await db.commit()
            except IntegrityError:
                # The partial unique index on active printer rows is the
                # authoritative single-dispatch guard. Another scheduler worker
                # won the reservation after this worker began its upload; leave
                # this item pending and never send the command.
                await db.rollback()
                logger.info(
                    "Queue item %s was not dispatched because printer %s was reserved concurrently",
                    item.id,
                    item.printer_id,
                )
                return

            if cas.rowcount == 0:
                # Cancellation, deletion or a queue hold won the race while the
                # file was being uploaded. Never publish MQTT for a row that is no longer ours.
                logger.info(
                    "Queue item %s was cancelled, removed or held during dispatch; cleaning up uploaded file",
                    item_id,
                )
                try:
                    await delete_file_async(
                        printer.ip_address,
                        printer.access_code,
                        remote_path,
                        socket_timeout=ftp_timeout,
                        printer_model=printer.model,
                    )
                except Exception as cleanup_err:
                    logger.debug("Queue item %s: cancelled-dispatch cleanup failed: %s", item_id, cleanup_err)
                return

        # Keep the ORM object in sync with the durable CAS before the command
        # boundary and confirmation scheduling below.
        item.status = "dispatching"
        if archive:
            item.archive_id = archive.id
        item.dispatched_at = now_utc
        item.dispatch_subtask_id = dispatch_subtask_id
        item.started_at = None
        item.error_message = None

        # Register only after the durable reservation succeeded. Otherwise a
        # losing concurrent worker leaves a two-hour expected-print entry that
        # could associate a later start event with the wrong job.
        if archive:
            from backend.app.main import register_expected_print

            register_expected_print(
                item.printer_id,
                remote_filename,
                archive.id,
                ams_mapping=ams_mapping,
                created_by_id=item.created_by_id,
                plate_id=item.plate_id,
            )

        for consumed_path in consumed_paths:
            try:
                consumed_path.unlink(missing_ok=True)
            except OSError as cleanup_err:
                logger.warning(
                    "TRANSIENT_LIBRARY_FILE_ORPHAN %s",
                    json.dumps(
                        {"queue_item_id": item.id, "path": str(consumed_path), "error": str(cleanup_err)},
                        sort_keys=True,
                    ),
                )

        # Clear the awaiting-plate-clear flag now that we're starting a new print
        printer_manager.set_awaiting_plate_clear(item.printer_id, False)
        logger.info("Queue item %s: Status set to 'dispatching'; performing final pre-send checks", item.id)

        # #1721: respect the user's explicit timelapse choice. The #1397
        # force-on at dispatch was removed because it caused per-layer nozzle
        # parking on slicer profiles with Timelapse Type = Smooth. Finish-photo
        # capture is now driven by the stg_cur=22 transition in bambu_mqtt.py
        # ("Filament unloading", toolhead parked, bed not yet dropped) with a
        # FINISH-state fallback — no need to force a video.
        effective_timelapse = bool(item.timelapse)

        # Start the print with AMS mapping, plate_id and print options.
        # nozzle_mapping rides through verbatim — JSON string captured from
        # Bambu Studio's project_file on VP intake (#1780); the MQTT layer
        # parses + injects it only for dual-nozzle models so a null on every
        # other model is a transparent pass-through.
        #
        # This second live check is deliberately the final operation before
        # project_file publish. The earlier post-upload check avoids creating a
        # reservation for known drying, while this one closes the narrow window
        # in which drying can begin during the reservation commit/setup above.
        command_boundary_drying = self._active_drying_ams_ids(item.printer_id)
        if command_boundary_drying:
            await self._prepare_drying_for_dispatch(
                db,
                item,
                item.printer_id,
                active_ams_ids=command_boundary_drying,
                release_dispatch_reservation=True,
            )
            if archive:
                from backend.app.main import unregister_expected_print

                unregister_expected_print(item.printer_id, remote_filename)
            printer_manager.clear_current_print_user(item.printer_id)
            logger.info(
                "Queue item %s: released dispatch reservation because printer %s began drying",
                item.id,
                item.printer_id,
            )
            return

        if heat_soak_complete:
            item = await lock_queue_item(db, item.id)
            if not item or item.status != "dispatching" or not printer_manager.is_connected(item.printer_id):
                await db.rollback()
                return

        started = printer_manager.start_print(
            item.printer_id,
            remote_filename,
            plate_id=item.plate_id or 1,
            ams_mapping=ams_mapping,
            bed_levelling=item.bed_levelling,
            flow_cali=item.flow_cali,
            vibration_cali=item.vibration_cali,
            layer_inspect=item.layer_inspect,
            timelapse=effective_timelapse,
            use_ams=item.use_ams,
            nozzle_offset_cali=item.nozzle_offset_cali,
            nozzle_mapping=item.nozzle_mapping,
            submission_id=dispatch_subtask_id,
        )

        if heat_soak_complete:
            await db.commit()

        if started:
            logger.info("Queue item %s: Print command sent successfully - %s", item.id, filename)

            # Register the local 3MF in the cover-cache so /cover skips FTP
            # (#1166 follow-up). file_path was resolved earlier from either the
            # archive or the library file row.
            if file_path is not None:
                cache_3mf_download(item.printer_id, remote_filename, file_path)

            # Confirmation deliberately runs in the background. A slow printer
            # only reserves its own durable ``dispatching`` row; it must not
            # stall dispatches to other printers for the acknowledgement window.
            self._schedule_dispatch_confirmation(
                queue_item_id=item.id,
                printer_id=item.printer_id,
                dispatch_subtask_id=dispatch_subtask_id,
            )
        else:
            # Clean up uploaded file from SD card to prevent phantom prints
            try:
                await delete_file_async(
                    printer.ip_address,
                    printer.access_code,
                    remote_path,
                    printer_model=printer.model,
                )
            except Exception:
                pass  # Best-effort — don't fail the error handler

            # Print command failed - revert status
            item.status = "failed"
            item.dispatched_at = None
            item.dispatch_subtask_id = None
            item.dispatched_ams_mapping = None
            item.started_at = None
            item.error_message = "Failed to send print command to printer"
            item.completed_at = datetime.now(timezone.utc)
            await db.commit()
            if archive:
                from backend.app.main import unregister_expected_print

                unregister_expected_print(item.printer_id, remote_filename)
            logger.error(
                f"Queue item {item.id}: Failed to start print on {printer.name} ({printer.model}) - "
                f"printer_manager.start_print() returned False. "
                f"This may indicate: printer not connected, MQTT error, unsupported model configuration, or firmware issue. "
                f"Check printer status and backend logs for details."
            )

            # Send failure notification
            await notification_service.on_queue_job_failed(
                job_name=filename.replace(".gcode.3mf", "").replace(".3mf", ""),
                printer_id=printer.id,
                printer_name=printer.name,
                reason="Failed to send print command to printer - check printer connection and status",
                db=db,
            )

            await self._power_off_if_needed(db, item)

    def _schedule_dispatch_confirmation(
        self,
        *,
        queue_item_id: int,
        printer_id: int,
        dispatch_subtask_id: str,
    ) -> None:
        """Run acknowledgement separately so one slow printer cannot block the queue."""
        spawn_background_task(
            self._confirm_dispatch(
                queue_item_id=queue_item_id,
                printer_id=printer_id,
                dispatch_subtask_id=dispatch_subtask_id,
            ),
            name=f"confirm-queue-dispatch-{queue_item_id}",
        )

    async def _confirm_dispatch(
        self,
        *,
        queue_item_id: int,
        printer_id: int,
        dispatch_subtask_id: str,
    ) -> None:
        """Promote a durable dispatch only after printer telemetry confirms it.

        This runs independently of ``check_queue``: a slow H2D acknowledgement
        must reserve only its own printer, not pause scheduling for every other
        printer in the fleet.
        """
        try:
            telemetry_status, last_status = await self._wait_for_print_start_ack(
                printer_id,
                dispatch_subtask_id=dispatch_subtask_id,
            )
        except Exception:
            logger.exception("Queue item %s: dispatch confirmation crashed", queue_item_id)
            return
        if telemetry_status == "printing":

            async def _promote(db: AsyncSession) -> bool:
                item = await db.get(PrintQueueItem, queue_item_id)
                if not item or item.status != "dispatching":
                    return False
                item.status = "printing"
                item.started_at = datetime.now(timezone.utc)
                item.error_message = None
                await db.commit()
                return True

            promoted = await run_with_retry(_promote, label=f"confirm queue dispatch {queue_item_id}")
            if not promoted:
                return

            await self._publish_queue_job_started(queue_item_id)
            return

        if telemetry_status in ("completed", "failed"):
            # The completion callback or the next recovery pass owns terminal
            # side effects; never turn a correlated terminal print into a retry.
            return

        async def _hold_for_review(db: AsyncSession) -> bool:
            item = await db.get(PrintQueueItem, queue_item_id)
            if not item or item.status != "dispatching":
                return False
            item.error_message = _DISPATCH_REVIEW_MESSAGE
            await db.commit()
            return True

        held = await run_with_retry(_hold_for_review, label=f"hold queue dispatch {queue_item_id}")
        if not held:
            return
        if telemetry_status == "dispatching":
            logger.warning(
                "Queue item %s: printer %d received project_file but did not enter a correlated active state; "
                "held for manual review",
                queue_item_id,
                printer_id,
            )
            return

        logger.warning(
            "Queue item %s: printer %d did not confirm print command; held for manual review",
            queue_item_id,
            printer_id,
        )
        client = printer_manager.get_client(printer_id)
        if client and hasattr(client, "force_reconnect_stale_session"):
            current_state = getattr(last_status, "state", None) if last_status else None
            client.force_reconnect_stale_session(
                f"queue print command unacknowledged after dispatch (state {current_state})"
            )

    async def _publish_queue_job_started(self, queue_item_id: int) -> None:
        """Publish the normal queue-start side effects for a confirmed job.

        Both live acknowledgement and restart recovery call this after the row
        has reached ``printing`` so notifications and the MQTT relay always
        describe printer-confirmed work.
        """
        try:
            async with async_session() as db:
                result = await db.execute(
                    select(PrintQueueItem)
                    .options(
                        selectinload(PrintQueueItem.archive),
                        selectinload(PrintQueueItem.library_file),
                        selectinload(PrintQueueItem.printer),
                    )
                    .where(PrintQueueItem.id == queue_item_id)
                )
                item = result.scalar_one_or_none()
                if not item or item.status != "printing" or not item.printer:
                    return

                source = item.archive or item.library_file
                filename = source.filename if source else f"Job #{item.id}"
                estimated_time = item.print_time_seconds or getattr(source, "print_time_seconds", None)
                printer = item.printer
                await notification_service.on_queue_job_started(
                    job_name=filename.replace(".gcode.3mf", "").replace(".3mf", ""),
                    printer_id=printer.id,
                    printer_name=printer.name,
                    db=db,
                    estimated_time=estimated_time,
                )

            from backend.app.services.mqtt_relay import mqtt_relay

            await mqtt_relay.on_queue_job_started(
                job_id=queue_item_id,
                filename=filename,
                printer_id=printer.id,
                printer_name=printer.name,
                printer_serial=printer.serial_number,
            )
        except Exception:
            logger.exception("Queue item %s: confirmed but failed to publish start side effects", queue_item_id)

    async def _wait_for_print_start_ack(
        self,
        printer_id: int,
        dispatch_subtask_id: str,
        timeout: float = 90.0,
        phase_b_timeout: float = 180.0,
        poll_interval: float = 3.0,
    ) -> tuple[str | None, object | None]:
        """Wait until a dispatched queue print reaches an active printer state.

        ``printer_manager.start_print()`` returning True only means the MQTT
        command was accepted locally. Dispatch is not considered successful
        until the printer reports PREPARE/SLICING/RUNNING/PAUSE with the exact
        submission id persisted for this attempt.
        """
        last_status = None
        landed_on_subtask = False
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = printer_manager.get_status(printer_id)
            if not status:
                await asyncio.sleep(poll_interval)
                continue
            last_status = status
            telemetry_status = _queue_status_from_dispatch_telemetry(status, dispatch_subtask_id)
            if telemetry_status == "printing":
                return telemetry_status, status
            if telemetry_status in ("dispatching", "completed", "failed"):
                # A terminal state can be left over from the previous print
                # while this dispatch's subtask id has already arrived. It
                # proves the printer saw the submission, but not that this
                # dispatch completed. Keep polling for PREPARE/RUNNING so a
                # mixed-generation update cannot strand the queue item.
                landed_on_subtask = True
                break
            await asyncio.sleep(poll_interval)

        if landed_on_subtask:
            phase_b_deadline = time.monotonic() + phase_b_timeout
            while time.monotonic() < phase_b_deadline:
                await asyncio.sleep(poll_interval)
                status = printer_manager.get_status(printer_id)
                if not status:
                    continue
                last_status = status
                telemetry_status = _queue_status_from_dispatch_telemetry(status, dispatch_subtask_id)
                if telemetry_status == "printing":
                    return telemetry_status, status

        return ("dispatching" if landed_on_subtask else None), last_status


# Global scheduler instance
scheduler = PrintScheduler()
