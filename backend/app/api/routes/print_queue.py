"""API routes for print queue management."""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, func, inspect, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.api.routes.library_variants import normalize_model_name, resolve_variant_model
from backend.app.core.auth import RequirePermissionIfAuthEnabled, require_ownership_permission, resolve_api_key_owner
from backend.app.core.config import settings
from backend.app.core.database import get_db
from backend.app.core.permissions import Permission
from backend.app.core.websocket import ws_manager
from backend.app.models.archive import PrintArchive
from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem, PrintQueueVariant
from backend.app.models.printer import Printer
from backend.app.models.project import Project
from backend.app.models.user import User
from backend.app.schemas.print_queue import (
    FilamentMatchRequest,
    FilamentMatchResponse,
    FilamentMatchSlotResult,
    FilamentMatchTray,
    PrintQueueBulkUpdate,
    PrintQueueBulkUpdateResponse,
    PrintQueueItemCreate,
    PrintQueueItemCreateResponse,
    PrintQueueItemResponse,
    PrintQueueItemUpdate,
    PrintQueueReorder,
    QueueHold,
    QueueVariantCreate,
    QueueVariantSummary,
)
from backend.app.services.chamber_heat_soak import abort_heat_soak, lock_queue_item, skip_heat_soak
from backend.app.services.filament_deficit import compute_deficit_for_queue_item
from backend.app.services.filament_match_service import assign_trays, check_fit, job_slots, sliced_nozzle_diameter
from backend.app.services.filament_matcher import build_ams_mapping
from backend.app.services.filament_requirements import (
    build_queue_filament_overrides,
    extract_filament_requirements,
    overrides_for_plate,
)
from backend.app.services.notification_service import notification_service
from backend.app.services.queue_hold import is_queue_held, set_queue_held
from backend.app.services.queue_waiting import waiting_reason_needs_action
from backend.app.utils.printer_models import is_gcode_compatible
from backend.app.utils.threemf_tools import (
    extract_bed_type_from_3mf,
    extract_filament_usage_from_3mf,
    extract_print_time_from_3mf,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/queue", tags=["queue"])


def _variant_summaries(item: PrintQueueItem) -> list[QueueVariantSummary]:
    """Cross-model candidates for display (#671), or [] if they weren't loaded.

    Every route that builds a queue response eager-loads ``variants``. Reading
    the attribute unguarded would still be a landmine for the next one that
    doesn't: a lazy load on an async session raises rather than degrading, so a
    forgotten ``selectinload`` would turn a card render into a 500.
    """
    if "variants" in inspect(item).unloaded:
        return []
    return [
        QueueVariantSummary(
            library_file_id=v.library_file_id,
            filename=v.library_file.filename if v.library_file else "",
            target_model=v.target_model,
            position=v.position,
        )
        for v in item.variants
    ]


# Local alias kept so existing call sites stay compact; the implementation lives
# in utils/threemf_tools.py so the notification path (main.py) can reuse it
# without importing from a routes module (#1785).
_extract_print_time_from_3mf = extract_print_time_from_3mf


def _assert_can_queue_archive(archive: PrintArchive, current_user: User | None) -> None:
    """Gate turning *archive* into a print. Raises rather than returning a verdict.

    Shared by every route that creates queue items from an archive, so a new
    one can't quietly become a weaker door to the same action than
    ``POST /queue/`` is.

    Two separate checks:

    * IDOR fix (maziggy/bambuddy-security #2): without this, a caller with
      QUEUE_CREATE could queue any user's archive even without ARCHIVES_READ on
      it — Landon's PoC enumerated this on admin's archives as operator1. Gate
      on ARCHIVES_READ_ALL OR ownership. 404 (not 403) so we don't leak "this
      id exists but you can't queue it" for enumeration.
    * Reprint perm gate (#1625): the removed ``/archives/{id}/reprint`` endpoint
      required ARCHIVES_REPRINT_OWN/ALL, and every route that replaces it must
      keep that gate or an operator with QUEUE_CREATE could reprint via a
      direct API call even when explicitly denied reprint perm. Mirrors the
      frontend ``canModify('archives', 'reprint', ...)`` helper: REPRINT_ALL
      allows any archive, REPRINT_OWN allows own only, ownerless archives
      require REPRINT_ALL (fail-closed).
    """
    if current_user is None:
        return
    if not current_user.has_permission(Permission.ARCHIVES_READ_ALL.value) and archive.created_by_id != current_user.id:
        raise HTTPException(404, "Archive not found")
    owns_archive = archive.created_by_id is not None and archive.created_by_id == current_user.id
    has_reprint = current_user.has_permission(Permission.ARCHIVES_REPRINT_ALL.value) or (
        owns_archive and current_user.has_permission(Permission.ARCHIVES_REPRINT_OWN.value)
    )
    if not has_reprint:
        raise HTTPException(
            status_code=403,
            detail="Permission archives:reprint_own or archives:reprint_all required",
        )


def _assert_can_queue_library_file(library_file: LibraryFile, current_user: User | None) -> None:
    """Gate turning *library_file* into a print — LIBRARY_READ_ALL or ownership."""
    if current_user is None:
        return
    if (
        not current_user.has_permission(Permission.LIBRARY_READ_ALL.value)
        and library_file.created_by_id != current_user.id
    ):
        raise HTTPException(404, "Library file not found")


async def _resolve_source_path(db: AsyncSession, item: PrintQueueItem) -> Path | None:
    """Resolve an existing queue item's source 3MF on disk, or None."""
    if item.archive_id:
        result = await db.execute(select(PrintArchive).where(PrintArchive.id == item.archive_id))
        archive = result.scalar_one_or_none()
        if archive:
            return settings.base_dir / archive.file_path
    elif item.library_file_id:
        result = await db.execute(LibraryFile.active().where(LibraryFile.id == item.library_file_id))
        library_file = result.scalar_one_or_none()
        if library_file:
            lib_path = Path(library_file.file_path)
            return lib_path if lib_path.is_absolute() else settings.base_dir / library_file.file_path
    return None


def _enrich_response(item: PrintQueueItem) -> PrintQueueItemResponse:
    """Add nested archive/printer/library_file info to response."""
    # Parse filament_overrides from JSON string
    filament_overrides_parsed = None
    if item.filament_overrides:
        try:
            filament_overrides_parsed = json.loads(item.filament_overrides)
        except json.JSONDecodeError:
            filament_overrides_parsed = None

    # Parse nozzle_mapping from JSON string (#1780 — H2C rack slicer-pick
    # preservation). Nullable opaque JSON blob stored verbatim from
    # BambuStudio's project_file; surface it parsed for the response model
    # and any future "edit print → nozzle" UI.
    nozzle_mapping_parsed = None
    if item.nozzle_mapping:
        try:
            nozzle_mapping_parsed = json.loads(item.nozzle_mapping)
        except json.JSONDecodeError:
            nozzle_mapping_parsed = None

    nozzles_info_parsed = None
    if item.nozzles_info:
        try:
            nozzles_info_parsed = json.loads(item.nozzles_info)
        except json.JSONDecodeError:
            nozzles_info_parsed = None

    item_dict = {
        "id": item.id,
        "printer_id": item.printer_id,
        "target_model": item.target_model,
        "target_location": item.target_location,
        "filament_overrides": filament_overrides_parsed,
        "waiting_reason": item.waiting_reason,
        "waiting_needs_action": waiting_reason_needs_action(item.waiting_reason),
        "archive_id": item.archive_id,
        "library_file_id": item.library_file_id,
        "position": item.position,
        "scheduled_time": item.scheduled_time,
        "require_previous_success": item.require_previous_success,
        "auto_off_after": item.auto_off_after,
        "manual_start": item.manual_start,
        "wait_for_drying_complete": bool(item.wait_for_drying_complete),
        "chamber_heat_soak": bool(item.chamber_heat_soak),
        "heat_soak_temperature": item.heat_soak_temperature,
        "heat_soak_minutes": item.heat_soak_minutes,
        "preheat_started_at": item.preheat_started_at,
        "filament_short": bool(item.filament_short),
        "skip_filament_check": bool(item.skip_filament_check),
        "plate_id": item.plate_id,
        "bed_levelling": item.bed_levelling,
        "flow_cali": item.flow_cali,
        "vibration_cali": item.vibration_cali,
        "layer_inspect": item.layer_inspect,
        "timelapse": item.timelapse,
        "use_ams": item.use_ams,
        "nozzle_offset_cali": item.nozzle_offset_cali,
        "status": item.status,
        "dispatched_at": item.dispatched_at,
        "started_at": item.started_at,
        "completed_at": item.completed_at,
        "error_message": item.error_message,
        "created_at": item.created_at,
        # User tracking (Issue #206)
        "created_by_id": item.created_by_id,
        "created_by_username": item.created_by.username if item.created_by else None,
        # Auto-print G-code injection
        "gcode_injection": item.gcode_injection,
        # H2C rack-swap nozzle pick (#1780)
        "nozzle_mapping": nozzle_mapping_parsed,
        "nozzles_info": nozzles_info_parsed,
        "cleanup_library_after_dispatch": item.cleanup_library_after_dispatch,
        # Cross-model alternatives (#671). Guarded rather than read directly:
        # every route that reaches here eager-loads the relationship, but a
        # caller that forgets would trigger a lazy load, and a lazy load on an
        # async session raises rather than degrading. An empty list is the
        # correct answer for the ordinary item this would most likely be.
        "variants": _variant_summaries(item),
    }
    response = PrintQueueItemResponse(**item_dict)
    if item.archive:
        # Soft-deleted archive: files are gone from disk but the row stays
        # (its filament/cost contribution still flows into stats per #1343).
        # Suppress the archive-derived UI surface so the queue page doesn't
        # 404-storm the thumbnail / plates / plate-thumbnail endpoints — the
        # frontend's existing truthy gate on archive_thumbnail covers it
        # (#1348 follow-up). The archive_deleted flag lets the UI render a
        # "source deleted" badge on these rows.
        if item.archive.deleted_at is not None:
            response.archive_deleted = True
        else:
            response.archive_name = item.archive.print_name or item.archive.filename
            response.archive_thumbnail = item.archive.thumbnail_path
            response.print_time_seconds = item.archive.print_time_seconds
            response.filament_used_grams = item.archive.filament_used_grams
            response.filament_type = item.archive.filament_type
            response.filament_color = item.archive.filament_color
            response.layer_height = item.archive.layer_height
            response.nozzle_diameter = item.archive.nozzle_diameter
            response.sliced_for_model = item.archive.sliced_for_model
            response.bed_type = item.archive.bed_type
            if item.plate_id:
                archive_path = settings.base_dir / item.archive.file_path
                if archive_path.exists():
                    plate_time = _extract_print_time_from_3mf(archive_path, item.plate_id)
                    plate_weight = sum(
                        f["used_g"] for f in extract_filament_usage_from_3mf(archive_path, item.plate_id)
                    )
                    plate_bed = extract_bed_type_from_3mf(archive_path, item.plate_id)
                    if plate_time is not None:
                        response.print_time_seconds = plate_time
                    if plate_weight > 0:
                        response.filament_used_grams = plate_weight
                    if plate_bed:
                        response.bed_type = plate_bed
    if item.library_file:
        response.library_file_name = (
            item.library_file.file_metadata.get("print_name") if item.library_file.file_metadata else None
        )
        if not response.library_file_name:
            response.library_file_name = item.library_file.filename
        response.library_file_thumbnail = item.library_file.thumbnail_path
        # Get metadata from library file if no archive
        if not item.archive and item.library_file.file_metadata:
            response.print_time_seconds = item.library_file.file_metadata.get("print_time_seconds")
            response.filament_used_grams = item.library_file.file_metadata.get("filament_used_grams")
            response.filament_type = item.library_file.file_metadata.get("filament_type")
            response.filament_color = item.library_file.file_metadata.get("filament_color")
            response.layer_height = item.library_file.file_metadata.get("layer_height")
            response.nozzle_diameter = item.library_file.file_metadata.get("nozzle_diameter")
            response.sliced_for_model = item.library_file.file_metadata.get("sliced_for_model")
            response.bed_type = item.library_file.file_metadata.get("bed_type")
        if item.plate_id:
            lib_path = Path(item.library_file.file_path)
            library_file_path = lib_path if lib_path.is_absolute() else settings.base_dir / item.library_file.file_path
            if library_file_path.exists():
                plate_time = _extract_print_time_from_3mf(library_file_path, item.plate_id)
                plate_weight = sum(
                    f["used_g"] for f in extract_filament_usage_from_3mf(library_file_path, item.plate_id)
                )
                plate_bed = extract_bed_type_from_3mf(library_file_path, item.plate_id)
                if plate_time is not None:
                    response.print_time_seconds = plate_time
                if plate_weight > 0:
                    response.filament_used_grams = plate_weight
                if plate_bed:
                    response.bed_type = plate_bed
    if item.printer:
        response.printer_name = item.printer.name
    return response


@router.get("/", response_model=list[PrintQueueItemResponse])
async def list_queue(
    printer_id: int | None = Query(None, description="Filter by printer (-1 for unassigned)"),
    status: str | None = Query(None, description="Filter by status"),
    target_model: str | None = Query(
        None, description="Filter by target model (also includes model-based items when combined with printer_id)"
    ),
    compatible: bool = Query(
        False,
        description="With a printer_id: keep only the items that printer can take now, by the same fit check as dispatch",
    ),
    db: AsyncSession = Depends(get_db),
    auth_result: tuple[User | None, bool] = Depends(
        require_ownership_permission(
            Permission.QUEUE_READ_ALL,
            Permission.QUEUE_READ_OWN,
        )
    ),
):
    """List all queue items, optionally filtered by printer or status.

    ``compatible`` narrows the result to the jobs the printer could run with what is loaded now:
    ``check_fit`` (nozzle, then every slot has a tray), the one fit check dispatch uses.
    """
    if compatible and (printer_id is None or printer_id < 0):
        raise HTTPException(400, "compatible needs a printer_id")
    if compatible:
        printer_model = (await db.execute(select(Printer.model).where(Printer.id == printer_id))).first()
        if printer_model is None:
            raise HTTPException(404, "Printer not found")
    user, can_read_all = auth_result
    query = (
        select(PrintQueueItem)
        .options(
            selectinload(PrintQueueItem.archive),
            selectinload(PrintQueueItem.printer),
            selectinload(PrintQueueItem.library_file),
            selectinload(PrintQueueItem.created_by),
            # Cross-model candidates (#671) and their files, for the card label.
            selectinload(PrintQueueItem.variants).selectinload(PrintQueueVariant.library_file),
        )
        .order_by(PrintQueueItem.printer_id.nulls_first(), PrintQueueItem.position)
    )
    if user is not None and not can_read_all:
        query = query.where(PrintQueueItem.created_by_id == user.id)

    if printer_id is not None:
        if printer_id == -1:
            # Special value: filter for unassigned items
            query = query.where(PrintQueueItem.printer_id.is_(None))
        else:
            # Resolve effective model: prefer explicit param, fall back to printer's DB model.
            # This ensures model-based "Any X" items are returned even when the frontend
            # doesn't send target_model (e.g. printer.model is NULL on the client side).
            effective_model = target_model
            if not effective_model:
                printer_row = (
                    await db.execute(select(Printer.model).where(Printer.id == printer_id))
                ).scalar_one_or_none()
                effective_model = printer_row

            if effective_model:
                # Include both printer-specific items AND model-based (unassigned) items
                model_based = func.lower(PrintQueueItem.target_model) == effective_model.lower()
                if compatible and printer_model[0]:
                    # A cross-model item (#671) carries its first candidate's model, but the
                    # scheduler walks every candidate, so any candidate for this model counts.
                    model_based = or_(
                        model_based,
                        PrintQueueItem.variants.any(
                            func.lower(PrintQueueVariant.target_model) == printer_model[0].lower()
                        ),
                    )
                query = query.where(
                    or_(
                        PrintQueueItem.printer_id == printer_id,
                        and_(PrintQueueItem.printer_id.is_(None), model_based),
                    )
                )
            else:
                query = query.where(PrintQueueItem.printer_id == printer_id)
    elif target_model:
        query = query.where(func.lower(PrintQueueItem.target_model) == target_model.lower())
    if status:
        query = query.where(PrintQueueItem.status == status)

    result = await db.execute(query)
    items = result.scalars().all()
    if compatible:
        items = [item for item in items if await _fits_printer(db, printer_id, printer_model[0], item)]
    return [_enrich_response(item) for item in items]


async def _fits_printer(db: AsyncSession, printer_id: int, printer_model: str | None, item: PrintQueueItem) -> bool:
    """Whether dispatch's fit check passes for this item on this printer's live trays.

    A cross-model item (#671) has no file of its own: the scheduler walks its candidates, so it
    fits when a candidate sliced for this printer's model does. The rows are already loaded by the
    list query, so nothing is looked up again.
    """
    if item.variants:
        sources = [
            (None, v.library_file, v.plate_id, v.filament_overrides)
            for v in item.variants
            if v.library_file is not None
            and v.library_file.deleted_at is None
            and printer_model
            and (v.target_model or "").lower() == printer_model.lower()
        ]
    else:
        sources = [(item.archive, item.library_file, item.plate_id, item.filament_overrides)]
    for archive, library_file, plate_id, overrides in sources:
        slots = await job_slots(
            db,
            archive_id=archive.id if archive else None,
            library_file_id=library_file.id if library_file else None,
            plate_id=plate_id,
            filament_overrides=overrides,
            archive=archive,
            library_file=library_file,
        )
        if await check_fit(db, printer_id, slots, sliced_nozzle_diameter(archive, library_file)) is None:
            return True
    return False


async def _resolve_queue_variants(
    db: AsyncSession,
    specs: list[QueueVariantCreate],
    current_user: User | None,
) -> list[tuple[QueueVariantCreate, LibraryFile, str]]:
    """Validate a cross-model candidate set and pair each file with its model (#671).

    Validated as a set, not file by file, because the failure modes are about the
    set: two candidates for the same printer give the resolver no basis to choose,
    and a set where nothing can ever run is a job that waits forever.

    At least one candidate must have an active printer — the rest may not, which
    is deliberate. Grouping the H2C slice before the H2C arrives is a reasonable
    thing to do, and refusing the whole queue action over it would be worse than
    letting that candidate simply never match.
    """
    file_ids = [s.library_file_id for s in specs]
    if len(set(file_ids)) != len(file_ids):
        raise HTTPException(400, "The same file cannot be listed twice as a variant")

    rows = (await db.execute(LibraryFile.active().where(LibraryFile.id.in_(file_ids)))).scalars().all()
    by_id = {f.id: f for f in rows}

    resolved: list[tuple[QueueVariantCreate, LibraryFile, str]] = []
    seen_models: dict[str, str] = {}
    any_active_printer = False

    for spec in specs:
        library_file = by_id.get(spec.library_file_id)
        # Same IDOR posture as the single-file path: a file the caller cannot read
        # is reported as missing rather than forbidden.
        if not library_file or (
            current_user
            and not current_user.has_permission(Permission.LIBRARY_READ_ALL.value)
            and library_file.created_by_id != current_user.id
        ):
            raise HTTPException(404, f"Library file not found: {spec.library_file_id}")

        from backend.app.utils.filename import InvalidFilenameError, validate_print_filename

        try:
            validate_print_filename(library_file.filename)
        except InvalidFilenameError as e:
            raise HTTPException(400, str(e)) from e

        model = resolve_variant_model(library_file, spec.target_model)
        if not model:
            raise HTTPException(
                400,
                f"{library_file.filename} does not say which printer it was sliced for — "
                "set its target model explicitly",
            )

        # Cross-model safety gate (#2578), per candidate. A set is only as safe as
        # its worst member, and model-based dispatch has no human in the loop.
        sliced_for = (library_file.file_metadata or {}).get("sliced_for_model")
        if not is_gcode_compatible(sliced_for, model):
            raise HTTPException(
                400,
                f"{library_file.filename} was sliced for {sliced_for} and cannot be dispatched to {model} printers",
            )

        if model in seen_models:
            raise HTTPException(
                400,
                f"{library_file.filename} and {seen_models[model]} are both for {model} — "
                "variants must target different printers",
            )
        seen_models[model] = library_file.filename

        has_printer = (
            (
                await db.execute(
                    select(Printer).where(Printer.model == model).where(Printer.is_active == True)  # noqa: E712
                )
            )
            .scalars()
            .first()
        )
        any_active_printer = any_active_printer or bool(has_printer)

        resolved.append((spec, library_file, model))

    if not any_active_printer:
        raise HTTPException(400, f"No active printers for any of: {', '.join(seen_models)}")

    return resolved


def _variant_values(
    spec: QueueVariantCreate,
    library_file: LibraryFile,
    model: str,
    position: int,
) -> dict:
    """Column values for one candidate, extracted from its own 3MF.

    Each candidate is a different slice, so its filament requirements and print
    time come from its own file rather than being inherited from the item.

    Returns values rather than a row so a quantity submission can build one row
    per copy without re-opening the 3MF for each.
    """
    lib_path = Path(library_file.file_path)
    file_path = lib_path if lib_path.is_absolute() else settings.base_dir / library_file.file_path

    filament_overrides_json = None
    print_time = (library_file.file_metadata or {}).get("print_time_seconds")

    if file_path.exists():
        if spec.plate_id:
            plate_time = _extract_print_time_from_3mf(file_path, spec.plate_id)
            if plate_time is not None:
                print_time = plate_time
        if spec.filament_overrides:
            # Same path as a single-file create: narrow to the plate, keep unknown slots so they are
            # rejected, then validate and normalise.
            requirements = extract_filament_requirements(file_path, spec.plate_id)
            try:
                resolved_overrides = build_queue_filament_overrides(
                    requirements,
                    overrides_for_plate(
                        [override.model_dump(exclude_unset=True) for override in spec.filament_overrides],
                        file_path,
                        spec.plate_id,
                        plate_requirements=requirements,
                        keep_unknown=True,
                    ),
                )
            except ValueError as e:
                raise HTTPException(400, f"{library_file.filename}: {e}") from e
            if resolved_overrides:
                filament_overrides_json = json.dumps(resolved_overrides)

    return {
        "position": position,
        "library_file_id": library_file.id,
        "target_model": model,
        "plate_id": spec.plate_id,
        "nozzle_mapping": json.dumps(spec.nozzle_mapping) if spec.nozzle_mapping else None,
        "filament_overrides": filament_overrides_json,
        "print_time_seconds": print_time,
    }


def _require_compatible_target(
    archive: PrintArchive | None,
    library_file: LibraryFile | None,
    printer: Printer | None,
    target_model: str | None,
) -> None:
    """Refuse to assign a file to a printer or model it was not sliced for."""
    sliced_for = None
    if archive:
        sliced_for = archive.sliced_for_model
    elif library_file:
        sliced_for = (library_file.file_metadata or {}).get("sliced_for_model")
    model = printer.model if printer else target_model
    if not is_gcode_compatible(sliced_for, model):
        raise HTTPException(400, f"File was sliced for {sliced_for} and cannot be dispatched to {model} printers")


@router.post("/", response_model=PrintQueueItemCreateResponse)
async def add_to_queue(
    data: PrintQueueItemCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User | None = RequirePermissionIfAuthEnabled(Permission.QUEUE_CREATE),
    api_key_owner: User | None = Depends(resolve_api_key_owner),
):
    """Add an item to the print queue."""
    actor = current_user or api_key_owner
    # Inserting a new item ahead of pending work is a separate privilege from
    # simply creating a queue item.  Keep the check here (rather than only in
    # the modal) so API callers cannot bypass the queue policy.
    if (
        (data.insert_at_top or data.insert_position is not None)
        and actor is not None
        and not actor.has_permission(Permission.QUEUE_INSERT_TOP.value)
    ):
        raise HTTPException(status_code=403, detail="Missing required permission: queue:insert_top")
    # Normalize target_model (e.g., "Bambu Lab X1E" / "C13" -> "X1E").
    # normalize_model_name resolves internal codes first: the previous
    # `normalize_printer_model(x) or normalize_printer_model_id(x)` chain never
    # reached the code map, because the first call returns unknown input
    # unchanged — so a "C13" target stayed "C13", matched no printer row and
    # left the item waiting forever. Identical result for every other spelling.
    target_model_norm = normalize_model_name(data.target_model)

    # Cross-model alternatives (#671): several sliced files, whichever printer
    # frees up first. The whole candidate set is validated before anything is
    # written — a half-valid set would produce a job that can only reach some of
    # the printers the user asked for, with nothing to say which.
    variant_specs: list[tuple[QueueVariantCreate, LibraryFile, str]] = []
    if data.variants:
        if data.printer_id:
            raise HTTPException(
                400, "Cannot specify both printer_id and variants — pick a printer or offer alternatives"
            )
        if data.archive_id or data.library_file_id:
            raise HTTPException(
                400, "Cannot combine variants with archive_id or library_file_id — the variants are the files"
            )
        variant_specs = await _resolve_queue_variants(db, data.variants, actor)
        # Mirror the first candidate onto the item so the queue listing
        # and the "Any H2S" label have something before a printer is
        # picked. Resolution overwrites it with whichever candidate actually runs.
        target_model_norm = variant_specs[0][2]

    # Validate that either archive_id or library_file_id is provided.
    # A cross-model item deliberately holds neither: its files live on the
    # variant rows. Pointing library_file_id at one of them would be worse than
    # useless — that FK is ON DELETE CASCADE, so deleting a single alternative
    # would take the whole queue item with it.
    if not data.archive_id and not data.library_file_id and not data.variants:
        raise HTTPException(400, "Either archive_id or library_file_id must be provided")

    # Cannot specify both printer_id and target_model
    if data.printer_id and target_model_norm:
        raise HTTPException(400, "Cannot specify both printer_id and target_model")

    # Validate printer exists (if assigned)
    target_printer = None
    if data.printer_id is not None:
        result = await db.execute(select(Printer).where(Printer.id == data.printer_id))
        target_printer = result.scalar_one_or_none()
        if not target_printer:
            raise HTTPException(400, "Printer not found")

    # Validate target_model has active printers. Skipped for cross-model items:
    # target_model there is just the first candidate, and _resolve_queue_variants
    # has already required that *some* candidate has a printer.
    if target_model_norm and not data.variants:
        result = await db.execute(
            select(Printer).where(Printer.model == target_model_norm).where(Printer.is_active == True)  # noqa: E712
        )
        if not result.scalars().first():
            raise HTTPException(400, f"No active printers for model: {target_model_norm}")

    # Validate archive exists (if provided) and get it for filament extraction
    archive = None
    if data.archive_id:
        result = await db.execute(select(PrintArchive).where(PrintArchive.id == data.archive_id))
        archive = result.scalar_one_or_none()
        if not archive:
            raise HTTPException(400, "Archive not found")
        # IDOR fix: without this check, a
        # caller with QUEUE_CREATE could queue any user's archive even
        # without ARCHIVES_READ on it — Landon's PoC enumerated this on
        # admin's archives as operator1. Gate on ARCHIVES_READ_ALL OR
        # ownership of the archive. 404 (not 403) so we don't leak
        # "this id exists but you can't queue it" for enumeration.
        if (
            actor is not None
            and not actor.has_permission(Permission.ARCHIVES_READ_ALL.value)
            and archive.created_by_id != actor.id
        ):
            raise HTTPException(404, "Archive not found")
        # Reprint perm gate (#1625): the removed /archives/{id}/reprint endpoint
        # required ARCHIVES_REPRINT_OWN/ALL; the unified queue route must keep
        # that gate or an operator with QUEUE_CREATE could reprint via direct
        # API call even if explicitly denied reprint perm. Mirrors the
        # frontend `canModify('archives', 'reprint', ...)` helper:
        # REPRINT_ALL allows any archive, REPRINT_OWN allows own only,
        # ownerless archives require REPRINT_ALL (fail-closed).
        if actor is not None:
            owns_archive = archive.created_by_id is not None and archive.created_by_id == actor.id
            has_reprint = actor.has_permission(Permission.ARCHIVES_REPRINT_ALL.value) or (
                owns_archive and actor.has_permission(Permission.ARCHIVES_REPRINT_OWN.value)
            )
            if not has_reprint:
                raise HTTPException(
                    status_code=403,
                    detail="Permission archives:reprint_own or archives:reprint_all required",
                )

    # Validate library file exists (if provided) and get it for filament extraction
    library_file = None
    if data.library_file_id:
        result = await db.execute(LibraryFile.active().where(LibraryFile.id == data.library_file_id))
        library_file = result.scalar_one_or_none()
        if not library_file:
            raise HTTPException(400, "Library file not found")
        _assert_can_queue_library_file(library_file, actor)
        # Bambu SD card is FAT32/exFAT — illegal filename chars would 553 at
        # FTP upload time (#1540). Reject at queue time so the user gets the
        # actionable error before waiting in queue.
        from backend.app.utils.filename import InvalidFilenameError, validate_print_filename

        try:
            validate_print_filename(library_file.filename)
        except InvalidFilenameError as e:
            raise HTTPException(400, str(e)) from e

    # The scheduler repeats this check for older rows and printer-model changes
    # after queue creation.
    _require_compatible_target(archive, library_file, target_printer, target_model_norm if not data.variants else None)

    # Resolve the source once for both default force-colour overrides and
    # model-based material validation.
    file_path = None
    if archive:
        archive_path = Path(archive.file_path)
        file_path = (
            archive_path if archive_path.is_absolute() else settings.base_dir / archive_path
        )  # SEC-PATH-OK: archive.file_path is DB-stored and internally generated; legacy rows may be absolute
    elif library_file:
        library_path = Path(library_file.file_path)
        file_path = (
            library_path if library_path.is_absolute() else settings.base_dir / library_path
        )  # SEC-PATH-OK: library_file.file_path is DB-stored and internally generated; external-library rows may be absolute

    requirements = extract_filament_requirements(file_path, data.plate_id) if file_path and file_path.exists() else []

    try:
        resolved_overrides = build_queue_filament_overrides(
            requirements,
            overrides_for_plate(
                [override.model_dump(exclude_unset=True) for override in data.filament_overrides]
                if data.filament_overrides
                else None,
                file_path,
                data.plate_id,
                plate_requirements=requirements,
                keep_unknown=True,
            ),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    filament_overrides_json = json.dumps(resolved_overrides) if resolved_overrides else None

    # Validate quantity
    quantity = max(1, data.quantity)

    # Get queue scope for this printer (or for unassigned/model-based items).
    if data.printer_id is not None:
        queue_scope = (
            PrintQueueItem.printer_id == data.printer_id,
            PrintQueueItem.status == "pending",
        )
    else:
        # For unassigned/model-based items, scope across all unassigned.
        queue_scope = (
            PrintQueueItem.printer_id.is_(None),
            PrintQueueItem.status == "pending",
        )

    # Serialize concurrent queue inserts to the same scope (#1625-followup).
    # The race: two concurrent ASAP inserts both compute MAX(position) before
    # either commits; in an empty scope, both INSERT at position 1 (duplicate).
    # In a non-empty scope, Postgres's row-level locks on the UPDATE shift
    # serialize naturally, but the empty-scope path has no rows to lock.
    # A transaction-scoped advisory lock keyed on the printer_id closes that
    # window; the lock is released automatically at commit/rollback. Different
    # printers don't contend. SQLite serializes writes implicitly so this is a
    # no-op there.
    #
    # Dialect is checked against the actual session binding, NOT the
    # `is_sqlite()` helper, because the test fixture overrides `get_db` with a
    # SQLite engine while `settings.database_url` still points at Postgres
    # (the helper reads settings). Inspecting the connection directly is the
    # right shape for any code that mutates SQL based on the live dialect.
    from sqlalchemy import text

    bind = db.get_bind()
    if bind.dialect.name == "postgresql":
        scope_key = data.printer_id if data.printer_id is not None else 0
        # 1625 namespaces the lock so it can't collide with other advisory
        # locks elsewhere in the codebase.
        await db.execute(text("SELECT pg_advisory_xact_lock(1625, :k)"), {"k": scope_key})

    insert_position = max(1, data.insert_position or 1)
    if data.insert_at_top or data.insert_position is not None:
        result = await db.execute(select(func.max(PrintQueueItem.position)).where(*queue_scope))
        max_pos = result.scalar() or 0
        insert_position = min(insert_position, max_pos + 1)
        await db.execute(
            update(PrintQueueItem)
            .where(*queue_scope)
            .where(PrintQueueItem.position >= insert_position)
            .values(position=PrintQueueItem.position + quantity)
        )
        start_position = insert_position
    else:
        result = await db.execute(select(func.max(PrintQueueItem.position)).where(*queue_scope))
        max_pos = result.scalar() or 0
        start_position = max_pos + 1

    # Resolve print_time_seconds (cache on item at creation)
    cached_print_time = None
    if archive:
        cached_print_time = archive.print_time_seconds
        if data.plate_id:
            archive_path = settings.base_dir / archive.file_path
            if archive_path.exists():
                plate_time = _extract_print_time_from_3mf(archive_path, data.plate_id)
                if plate_time is not None:
                    cached_print_time = plate_time
    elif library_file:
        if library_file.file_metadata:
            cached_print_time = library_file.file_metadata.get("print_time_seconds")
        if data.plate_id:
            lib_path = Path(library_file.file_path)
            library_file_path = lib_path if lib_path.is_absolute() else settings.base_dir / library_file.file_path
            if library_file_path.exists():
                plate_time = _extract_print_time_from_3mf(library_file_path, data.plate_id)
                if plate_time is not None:
                    cached_print_time = plate_time

    # Validate project exists before insert so a bogus ID yields 404, not an FK-constraint 500
    if data.project_id is not None:
        project_result = await db.execute(select(Project).where(Project.id == data.project_id))
        if not project_result.scalar_one_or_none():
            raise HTTPException(status_code=404, detail="Project not found")

    items = []
    for i in range(quantity):
        item = PrintQueueItem(
            printer_id=data.printer_id,
            target_model=target_model_norm,
            target_location=data.target_location,
            filament_overrides=filament_overrides_json,
            archive_id=data.archive_id,
            library_file_id=data.library_file_id,
            scheduled_time=data.scheduled_time,
            require_previous_success=data.require_previous_success,
            auto_off_after=data.auto_off_after,
            manual_start=data.manual_start,
            wait_for_drying_complete=data.wait_for_drying_complete,
            chamber_heat_soak=data.chamber_heat_soak,
            heat_soak_temperature=data.heat_soak_temperature,
            heat_soak_minutes=data.heat_soak_minutes,
            skip_filament_check=data.skip_filament_check,
            plate_id=data.plate_id,
            bed_levelling=data.bed_levelling,
            flow_cali=data.flow_cali,
            vibration_cali=data.vibration_cali,
            layer_inspect=data.layer_inspect,
            timelapse=data.timelapse,
            use_ams=data.use_ams,
            nozzle_offset_cali=data.nozzle_offset_cali,
            gcode_injection=data.gcode_injection,
            project_id=data.project_id,
            position=start_position + i,
            status="pending",
            created_by_id=actor.id if actor else None,
            print_time_seconds=cached_print_time,
        )
        db.add(item)
        items.append(item)

    if variant_specs:
        variant_values = [
            _variant_values(spec, library_file, model, position)
            for position, (spec, library_file, model) in enumerate(variant_specs)
        ]
        # The Timeline needs an estimate before any printer is known, so the row
        # carries the shortest candidate's estimate. Resolution replaces it with the one
        # that actually runs.
        estimates = [v["print_time_seconds"] for v in variant_values if v["print_time_seconds"]]
        for item in items:
            # Each copy gets its own candidate rows — attempt counts are
            # per-item, and copies must be free to land on different printers.
            item.variants.extend(PrintQueueVariant(**values) for values in variant_values)
            item.print_time_seconds = min(estimates) if estimates else None

    try:
        await db.commit()
        await ws_manager.send_queue_work_changed()
    except SQLAlchemyError:
        # Keep a compact queue-specific breadcrumb alongside the traceback
        # emitted by the HTTP exception boundary. IDs are enough to identify
        # the operation; avoid logging the request body or source filenames.
        logger.error(
            "Queue insert database commit failed "
            "(archive_id=%s, library_file_id=%s, printer_id=%s, target_model=%s, quantity=%s)",
            data.archive_id,
            data.library_file_id,
            data.printer_id,
            target_model_norm,
            quantity,
        )
        raise

    # Don't make a new job wait out the scheduler's poll interval. Outside the
    # try above so it only runs once the commit has succeeded.
    from backend.app.services.print_scheduler import scheduler

    scheduler.wake()

    # Refresh the first item for the response
    item = items[0]
    await db.refresh(item)
    await db.refresh(item, ["archive", "printer", "library_file", "created_by"])

    source_name = f"archive {data.archive_id}" if data.archive_id else f"library file {data.library_file_id}"
    target_desc = data.printer_id or (f"model {target_model_norm}" if target_model_norm else "unassigned")
    qty_desc = f" (×{quantity})" if quantity > 1 else ""
    logger.info("Added %s to queue for %s%s", source_name, target_desc, qty_desc)

    # MQTT relay - publish queue job added
    try:
        from backend.app.services.mqtt_relay import mqtt_relay

        await mqtt_relay.on_queue_job_added(
            job_id=item.id,
            filename=item.archive.filename if item.archive else "",
            printer_id=item.printer_id,
            printer_name=item.printer.name if item.printer else None,
        )
    except Exception:
        pass  # Don't fail queue add if MQTT fails

    # Send notification for job added
    try:
        job_name = (
            item.archive.filename
            if item.archive
            else item.library_file.filename
            if item.library_file
            else f"Job #{item.id}"
        )
        job_name = job_name.replace(".gcode.3mf", "").replace(".3mf", "")
        if quantity > 1:
            job_name = f"{job_name} ×{quantity}"
        target = (
            item.printer.name if item.printer else (f"Any {item.target_model}" if target_model_norm else "Unassigned")
        )
        await notification_service.on_queue_job_added(
            job_name=job_name,
            target=target,
            db=db,
            printer_id=item.printer_id,
            printer_name=item.printer.name if item.printer else None,
        )
    except Exception:
        pass  # Don't fail queue add if notification fails

    return PrintQueueItemCreateResponse(
        **_enrich_response(item).model_dump(),
        created_queue_item_ids=[created.id for created in items],
    )


@router.patch("/bulk", response_model=PrintQueueBulkUpdateResponse)
async def bulk_update_queue_items(
    data: PrintQueueBulkUpdate,
    db: AsyncSession = Depends(get_db),
    auth_result: tuple[User | None, bool] = Depends(
        require_ownership_permission(
            Permission.QUEUE_UPDATE_ALL,
            Permission.QUEUE_UPDATE_OWN,
        )
    ),
):
    """Bulk update multiple queue items with the same values.

    Only pending items can be updated. Non-pending items are skipped.
    Items not owned by the user are also skipped (unless user has *_all permission).
    """
    user, can_modify_all = auth_result

    if not data.item_ids:
        raise HTTPException(400, "No item IDs provided")

    # Get fields to update (exclude item_ids and unset fields)
    update_data = data.model_dump(exclude={"item_ids"}, exclude_unset=True)
    if not update_data:
        raise HTTPException(400, "No fields to update")

    # Validate printer_id if being changed
    target_printer = None
    if "printer_id" in update_data and update_data["printer_id"] is not None:
        result = await db.execute(select(Printer).where(Printer.id == update_data["printer_id"]))
        target_printer = result.scalar_one_or_none()
        if not target_printer:
            raise HTTPException(400, "Printer not found")

    # Fetch all items
    result = await db.execute(select(PrintQueueItem).where(PrintQueueItem.id.in_(data.item_ids)))
    items = result.scalars().all()

    updated_count = 0
    skipped_count = 0

    for item in items:
        item = await lock_queue_item(db, item.id)
        if not item or item.status != "pending" or item.dispatching_at is not None:
            skipped_count += 1
            continue

        # Ownership check
        if not can_modify_all and item.created_by_id != user.id:
            skipped_count += 1
            continue

        # One item that cannot take the printer refuses the whole request; nothing is committed.
        if target_printer:
            # Same rule as the single-item route: alternatives own the printer decision.
            has_variants = await db.scalar(
                select(PrintQueueVariant.id).where(PrintQueueVariant.queue_item_id == item.id).limit(1)
            )
            if has_variants:
                raise HTTPException(
                    400, "This job has printer alternatives — remove them before assigning a printer or model"
                )
            archive = await db.get(PrintArchive, item.archive_id) if item.archive_id else None
            library_file = await db.get(LibraryFile, item.library_file_id) if item.library_file_id else None
            _require_compatible_target(archive, library_file, target_printer, None)

        for field, value in update_data.items():
            setattr(item, field, value)
        # A printer replaces model targeting; a job cannot have both.
        if target_printer:
            item.target_model = None
            item.target_location = None
        updated_count += 1

    await db.commit()
    await ws_manager.send_queue_work_changed()

    logger.info("Bulk updated %s queue items, skipped %s", updated_count, skipped_count)
    return PrintQueueBulkUpdateResponse(
        updated_count=updated_count,
        skipped_count=skipped_count,
        message=f"Updated {updated_count} items"
        + (f", skipped {skipped_count} non-pending/not-owned" if skipped_count else ""),
    )


@router.get("/hold", response_model=QueueHold)
async def get_queue_hold(
    db: AsyncSession = Depends(get_db),
    _: tuple[User | None, bool] = Depends(
        require_ownership_permission(
            Permission.QUEUE_READ_ALL,
            Permission.QUEUE_READ_OWN,
        )
    ),
):
    """Whether the queue is on hold. Anyone who can read the queue can see why nothing starts."""
    return QueueHold(held=await is_queue_held(db))


@router.put("/hold", response_model=QueueHold)
async def set_queue_hold(
    data: QueueHold,
    db: AsyncSession = Depends(get_db),
    user: User | None = RequirePermissionIfAuthEnabled(Permission.QUEUE_UPDATE_ALL),
):
    """Hold or release the whole queue. Job order and job settings are not touched."""
    await set_queue_held(db, data.held)
    if not data.held:
        from backend.app.services.print_scheduler import scheduler

        scheduler.wake()
    logger.info("Queue hold %s by %s", "set" if data.held else "released", user.username if user else "anonymous")
    await ws_manager.send_queue_work_changed()
    return data


@router.get("/{item_id}", response_model=PrintQueueItemResponse)
async def get_queue_item(
    item_id: int,
    db: AsyncSession = Depends(get_db),
    auth_result: tuple[User | None, bool] = Depends(
        require_ownership_permission(
            Permission.QUEUE_READ_ALL,
            Permission.QUEUE_READ_OWN,
        )
    ),
):
    """Get a specific queue item."""
    current_user, can_read_all = auth_result
    result = await db.execute(
        select(PrintQueueItem)
        .options(
            selectinload(PrintQueueItem.archive),
            selectinload(PrintQueueItem.printer),
            selectinload(PrintQueueItem.library_file),
            selectinload(PrintQueueItem.created_by),
            # Cross-model candidates (#671) and their files, for the card label.
            selectinload(PrintQueueItem.variants).selectinload(PrintQueueVariant.library_file),
        )
        .where(PrintQueueItem.id == item_id)
    )
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(404, "Queue item not found")
    if (
        current_user is not None
        and not can_read_all
        and (item.created_by_id is None or item.created_by_id != current_user.id)
    ):
        raise HTTPException(404, "Queue item not found")
    return _enrich_response(item)


@router.patch("/{item_id}", response_model=PrintQueueItemResponse)
async def update_queue_item(
    item_id: int,
    data: PrintQueueItemUpdate,
    db: AsyncSession = Depends(get_db),
    auth_result: tuple[User | None, bool] = Depends(
        require_ownership_permission(
            Permission.QUEUE_UPDATE_ALL,
            Permission.QUEUE_UPDATE_OWN,
        )
    ),
):
    """Update a queue item."""
    user, can_modify_all = auth_result

    item = await lock_queue_item(db, item_id)
    if item:
        # Keep the write lock from above while eager-loading candidates for the
        # edit guard and response payload.
        result = await db.execute(
            select(PrintQueueItem)
            .options(selectinload(PrintQueueItem.variants).selectinload(PrintQueueVariant.library_file))
            .where(PrintQueueItem.id == item_id)
        )
        item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(404, "Queue item not found")

    # Ownership check
    if not can_modify_all:
        if item.created_by_id != user.id:
            raise HTTPException(403, "You can only update your own queue items")

    if item.status not in ("pending", "preheating"):
        raise HTTPException(400, "Can only update pending items")

    if item.status == "pending" and item.dispatching_at is not None:
        raise HTTPException(409, "Item is being dispatched — cancel it first to make changes")

    update_data = data.model_dump(exclude_unset=True)

    # Normalize target_model if being updated (see add_to_queue for why the
    # code map has to run first).
    if "target_model" in update_data and update_data["target_model"]:
        update_data["target_model"] = normalize_model_name(update_data["target_model"])

    # A cross-model item (#671) owns its own printer decision: each candidate
    # carries its model, and the resolver folds the winner onto the row at
    # dispatch. Assigning a printer here would leave a row with variants *and* a
    # printer_id, and the fixed-printer branch of the scheduler wins that race —
    # so it would dispatch a row whose library_file_id is still null and die in
    # the upload. Narrowing target_model is refused for the same reason: it
    # would silently discard every alternative the user queued.
    #
    # Compared against the current value rather than merely present, because the
    # edit dialog re-sends target_model unchanged on every save.
    if item.variants:
        for field in ("printer_id", "target_model"):
            if field in update_data and update_data[field] != getattr(item, field):
                raise HTTPException(
                    400,
                    "This job has printer alternatives — remove them before assigning a printer or model",
                )

    # Cannot specify both printer_id and target_model
    new_printer_id = update_data.get("printer_id", item.printer_id)
    new_target_model = update_data.get("target_model", item.target_model)
    if new_printer_id and new_target_model:
        raise HTTPException(400, "Cannot specify both printer_id and target_model")

    # Validate new printer_id if being changed (and not None)
    target_printer = None
    if "printer_id" in update_data and update_data["printer_id"] is not None:
        result = await db.execute(select(Printer).where(Printer.id == update_data["printer_id"]))
        target_printer = result.scalar_one_or_none()
        if not target_printer:
            raise HTTPException(400, "Printer not found")

    # Validate target_model has active printers
    if "target_model" in update_data and update_data["target_model"]:
        result = await db.execute(
            select(Printer).where(Printer.model == update_data["target_model"]).where(Printer.is_active == True)  # noqa: E712
        )
        if not result.scalars().first():
            raise HTTPException(400, f"No active printers for model: {update_data['target_model']}")

    if target_printer or update_data.get("target_model"):
        archive = await db.get(PrintArchive, item.archive_id) if item.archive_id else None
        library_file = await db.get(LibraryFile, item.library_file_id) if item.library_file_id else None
        _require_compatible_target(archive, library_file, target_printer, update_data.get("target_model"))

    # "Print Anyway" acknowledged while editing: persist it and clear any
    # existing deficit block, as the start route does, so the scheduler does
    # not re-flag the edited item on its next tick (#184).
    if update_data.get("skip_filament_check"):
        update_data["filament_short"] = False

    async def _queue_source_path() -> Path | None:
        if item.archive_id:
            archive_result = await db.execute(select(PrintArchive).where(PrintArchive.id == item.archive_id))
            archive = archive_result.scalar_one_or_none()
            if archive:
                archive_path = Path(archive.file_path)
                return (
                    archive_path if archive_path.is_absolute() else settings.base_dir / archive_path
                )  # SEC-PATH-OK: archive.file_path is DB-stored and internally generated; legacy rows may be absolute
        elif item.library_file_id:
            library_result = await db.execute(select(LibraryFile).where(LibraryFile.id == item.library_file_id))
            library_file = library_result.scalar_one_or_none()
            if library_file:
                library_path = Path(library_file.file_path)
                return (
                    library_path if library_path.is_absolute() else settings.base_dir / library_path
                )  # SEC-PATH-OK: library_file.file_path is DB-stored and may refer to configured external libraries
        return None

    async def _resolved_filament_overrides(provided_overrides: list[dict] | None) -> list[dict]:
        source_path = await _queue_source_path()
        plate_id = update_data.get("plate_id", item.plate_id)
        requirements = (
            extract_filament_requirements(source_path, plate_id) if source_path and source_path.exists() else []
        )
        return build_queue_filament_overrides(
            requirements,
            overrides_for_plate(
                provided_overrides,
                source_path,
                plate_id,
                plate_requirements=requirements,
                keep_unknown=True,
            ),
        )

    # A plate change points at a different sliced filament set. If the client
    # did not provide explicit overrides, rebuild them from the new plate so the
    # scheduler does not enforce the previous plate's colour requirements.
    if "plate_id" in update_data and "filament_overrides" not in update_data:
        try:
            resolved_overrides = await _resolved_filament_overrides(None)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        # Keep the user's per-slot match switches (by slot_id). Pins are tray-specific and so are
        # not carried to the new plate.
        try:
            previous = json.loads(item.filament_overrides) if item.filament_overrides else []
        except (json.JSONDecodeError, TypeError):
            previous = []
        previous_by_slot = {o.get("slot_id"): o for o in previous if isinstance(o, dict)}
        for override in resolved_overrides:
            old = previous_by_slot.get(override["slot_id"], {})
            for flag in ("force_color_match", "force_series_match"):
                if type(old.get(flag)) is bool:
                    override[flag] = old[flag]
        update_data["filament_overrides"] = json.dumps(resolved_overrides) if resolved_overrides else None

    # Serialize filament_overrides to JSON for TEXT column storage
    if "filament_overrides" in update_data:
        provided_overrides = update_data["filament_overrides"]
        if isinstance(provided_overrides, str):
            pass
        elif provided_overrides:
            try:
                resolved_overrides = await _resolved_filament_overrides(provided_overrides)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e)) from e
            update_data["filament_overrides"] = json.dumps(resolved_overrides) if resolved_overrides else None
        else:
            update_data["filament_overrides"] = None

    # Serialize H2C rack-swap nozzle pick (#1780) to JSON for TEXT column
    # storage; same Text-as-opaque-blob convention as filament_overrides above.
    if "nozzle_mapping" in update_data:
        update_data["nozzle_mapping"] = (
            json.dumps(update_data["nozzle_mapping"]) if update_data["nozzle_mapping"] else None
        )

    # Validation above contains awaits, so a scheduler worker may have claimed
    # this row after the initial guard. Re-check immediately before mutating it.
    if item.status == "pending":
        claimed = (
            await db.execute(select(PrintQueueItem.dispatching_at).where(PrintQueueItem.id == item_id))
        ).scalar_one_or_none()
        if claimed is not None:
            raise HTTPException(409, "Item is being dispatched — cancel it first to make changes")

    if item.status == "preheating":
        await abort_heat_soak(db, item, "Heat soak stopped for editing", status="pending")
        item = await lock_queue_item(db, item_id)
        update_data["manual_start"] = True

    for field, value in update_data.items():
        setattr(item, field, value)

    # A job postponed to a future time is no longer waiting on a printer, so a
    # self-resolving reason recorded before the edit (such as "Busy: P1S - 1")
    # is stale. One that needs a person is still true and is kept.
    new_schedule = update_data.get("scheduled_time")
    if new_schedule is not None and item.waiting_reason and not waiting_reason_needs_action(item.waiting_reason):
        if new_schedule.tzinfo is None:
            new_schedule = new_schedule.replace(tzinfo=timezone.utc)
        if new_schedule > datetime.now(timezone.utc):
            item.waiting_reason = None

    await db.commit()
    await ws_manager.send_queue_work_changed()
    await db.refresh(item, ["archive", "printer", "library_file", "created_by"])

    logger.info("Updated queue item %s", item_id)
    return _enrich_response(item)


@router.delete("/{item_id}")
async def delete_queue_item(
    item_id: int,
    db: AsyncSession = Depends(get_db),
    auth_result: tuple[User | None, bool] = Depends(
        require_ownership_permission(
            Permission.QUEUE_DELETE_ALL,
            Permission.QUEUE_DELETE_OWN,
        )
    ),
):
    """Remove an item, preserving the last source for an active order plate."""
    user, can_modify_all = auth_result

    item = await lock_queue_item(db, item_id)
    if not item:
        raise HTTPException(404, "Queue item not found")

    # Ownership check
    if not can_modify_all:
        if item.created_by_id != user.id:
            raise HTTPException(403, "You can only delete your own queue items")

    if item.status in ("dispatching", "printing"):
        raise HTTPException(400, "Cannot delete an item that is being dispatched or is currently printing")

    if item.status == "preheating":
        await abort_heat_soak(db, item, "Heat soak deleted", status="cancelled")
        item = await lock_queue_item(db, item_id)
    await db.delete(item)
    await db.commit()
    await ws_manager.send_queue_work_changed()

    from backend.app.services.print_scheduler import scheduler

    scheduler.cancel_inflight(item_id)

    logger.info("Deleted queue item %s", item_id)
    return {"message": "Queue item deleted", "deleted": True}


@router.post("/reorder")
async def reorder_queue(
    data: PrintQueueReorder,
    db: AsyncSession = Depends(get_db),
    auth_result: tuple[User | None, bool] = Depends(
        require_ownership_permission(
            Permission.QUEUE_UPDATE_ALL,
            Permission.QUEUE_UPDATE_OWN,
        )
    ),
):
    """Bulk update positions for pending queue items within the caller's scope."""
    user, can_modify_all = auth_result
    if user is not None and not user.has_permission(Permission.QUEUE_REORDER.value):
        raise HTTPException(403, "You do not have permission to reorder queue items")

    item_ids = [reorder_item.id for reorder_item in data.items]
    if len(item_ids) != len(set(item_ids)):
        raise HTTPException(400, "Duplicate queue item IDs are not allowed")
    if not item_ids:
        return {"message": "Reordered 0 items"}

    result = await db.execute(select(PrintQueueItem).where(PrintQueueItem.id.in_(item_ids)).with_for_update())
    items_by_id = {item.id: item for item in result.scalars().all()}

    if user is not None and not can_modify_all:
        requested_items = [items_by_id.get(item_id) for item_id in item_ids]
        if any(item is None for item in requested_items):
            raise HTTPException(404, "Queue item not found")
        if any(item.status != "pending" for item in requested_items if item is not None):
            raise HTTPException(400, "Only pending queue items can be reordered")
        if any(item.created_by_id != user.id for item in requested_items if item is not None):
            raise HTTPException(403, "You can only reorder your own queue items")

        # An own-only caller may rearrange an owned contiguous block, but must
        # not be able to jump it over another user's item by submitting an
        # arbitrary position.  The submitted positions therefore have to be
        # the same positions currently occupied by the requested items, and
        # every pending item in that interval must be part of the request.
        requested_positions = {
            item_id: reorder_item.position for item_id, reorder_item in zip(item_ids, data.items, strict=True)
        }
        current_positions = {item.id: item.position for item in requested_items if item is not None}
        if set(requested_positions.values()) != set(current_positions.values()):
            raise HTTPException(403, "You can only reorder your own contiguous queue items")

        queue_printer_id = requested_items[0].printer_id
        if any(item.printer_id != queue_printer_id for item in requested_items):
            raise HTTPException(400, "Queue items must belong to the same printer")
        pending_query = (
            select(PrintQueueItem)
            .where(PrintQueueItem.status == "pending")
            .where(
                PrintQueueItem.printer_id.is_(None)
                if queue_printer_id is None
                else PrintQueueItem.printer_id == queue_printer_id
            )
            .where(PrintQueueItem.position >= min(current_positions.values()))
            .where(PrintQueueItem.position <= max(current_positions.values()))
            .with_for_update()
        )
        pending_result = await db.execute(pending_query)
        blocked_items = [item for item in pending_result.scalars().all() if item.id not in items_by_id]
        if blocked_items:
            raise HTTPException(403, "You can only reorder your own contiguous queue items")

    updated_count = 0
    for reorder_item in data.items:
        item = items_by_id.get(reorder_item.id)
        if item and item.status == "pending":
            item.position = reorder_item.position
            updated_count += 1

    await db.commit()
    logger.info("Reordered %s queue items", len(data.items))
    return {"message": f"Reordered {len(data.items)} items"}


@router.post("/filament-match", response_model=FilamentMatchResponse)
async def preview_filament_match(
    data: FilamentMatchRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User | None = RequirePermissionIfAuthEnabled(Permission.QUEUE_CREATE),
    api_key_owner: User | None = Depends(resolve_api_key_owner),
):
    """Preview which loaded tray each filament slot of a file would use on a printer.

    Runs the same assignment function dispatch uses, on the printer's live trays, so the print
    dialog shows what dispatch would do. Nothing is stored.
    """
    from backend.app.services.filament_label import label_fields
    from backend.app.services.filament_match_service import UnknownSlotsError, preview_match

    actor = current_user or api_key_owner
    if data.archive_id is not None:
        archive = (
            await db.execute(select(PrintArchive).where(PrintArchive.id == data.archive_id))
        ).scalar_one_or_none()
        # 404 for an archive the caller may not read, as when queueing it.
        if not archive or (
            actor is not None
            and not actor.has_permission(Permission.ARCHIVES_READ_ALL.value)
            and archive.created_by_id != actor.id
        ):
            raise HTTPException(404, "Archive not found")
    else:
        library_file = (
            await db.execute(LibraryFile.active().where(LibraryFile.id == data.library_file_id))
        ).scalar_one_or_none()
        if not library_file:
            raise HTTPException(404, "Library file not found")
        _assert_can_queue_library_file(library_file, actor)

    if not (await db.execute(select(Printer.id).where(Printer.id == data.printer_id))).scalar_one_or_none():
        raise HTTPException(404, "Printer not found")

    try:
        matches = await preview_match(
            db,
            data.printer_id,
            archive_id=data.archive_id,
            library_file_id=data.library_file_id,
            plate_id=data.plate_id,
            slot_settings=[
                {
                    "slot_id": s.slot_id,
                    "force_color_match": s.force_color_match,
                    "force_series_match": s.force_series_match,
                    "pinned_tray_id": s.pinned_tray_id,
                }
                for s in data.slots
            ],
        )
    except UnknownSlotsError as exc:
        raise HTTPException(422, str(exc)) from exc
    if matches is None:
        raise HTTPException(409, "Printer status is not available")

    def _tray(tray: dict) -> FilamentMatchTray:
        return FilamentMatchTray(
            global_tray_id=tray["global_tray_id"],
            **label_fields(tray["type"], tray["tray_info_idx"], tray["color"]),
            color=tray["color"],
            tray_info_idx=tray["tray_info_idx"] or "",
            extruder_id=tray["extruder_id"],
        )

    results = [
        FilamentMatchSlotResult(
            slot_id=m.slot.slot_id,
            tray=_tray(m.tray) if m.tray is not None else None,
            eligible_trays=[_tray(t) for t in matches.eligible.get(m.slot.slot_id, [])],
        )
        for m in matches
    ]
    return FilamentMatchResponse(slots=results, ams_mapping=build_ams_mapping(matches))


@router.post("/printer/{printer_id}/resume")
async def resume_queue_after_failure(
    printer_id: int,
    db: AsyncSession = Depends(get_db),
    _: User | None = RequirePermissionIfAuthEnabled(Permission.QUEUE_UPDATE_ALL),
):
    """Clear the previous-success gate for a printer and restore skipped items.

    Single atomic op (#1818):

    * Sets ``gate_acknowledged=True`` on every ``failed`` / ``aborted`` queue
      item for this printer that's still in the scheduler's lookback window,
      so the next ``_check_previous_success`` call ignores them.
    * Restores ``skipped`` items whose ``error_message`` matches the
      scheduler's exact "Previous print failed or was aborted" gate string
      back to ``pending`` (clears ``error_message`` + ``completed_at``).

    Returns counts so the UI can render a precise toast. No-op endpoint
    (zero counts) when called against a printer with no gate to clear.
    """
    result = await db.execute(select(Printer).where(Printer.id == printer_id))
    printer = result.scalar_one_or_none()
    if not printer:
        raise HTTPException(404, "Printer not found")

    ack_result = await db.execute(
        select(PrintQueueItem)
        .where(PrintQueueItem.printer_id == printer_id)
        .where(PrintQueueItem.status.in_(["failed", "aborted"]))
        .where(PrintQueueItem.gate_acknowledged == False)  # noqa: E712
    )
    to_ack = ack_result.scalars().all()
    for failed_item in to_ack:
        failed_item.gate_acknowledged = True

    restore_result = await db.execute(
        select(PrintQueueItem)
        .where(PrintQueueItem.printer_id == printer_id)
        .where(PrintQueueItem.status == "skipped")
        .where(PrintQueueItem.error_message == "Previous print failed or was aborted")
    )
    to_restore = restore_result.scalars().all()
    for skipped_item in to_restore:
        skipped_item.status = "pending"
        skipped_item.error_message = None
        skipped_item.completed_at = None

    await db.commit()
    await ws_manager.send_queue_work_changed()

    logger.info(
        "Resume after failure on printer %s: acknowledged %d failure(s), restored %d skipped item(s)",
        printer_id,
        len(to_ack),
        len(to_restore),
    )
    return {"acknowledged": len(to_ack), "restored": len(to_restore)}


@router.post("/{item_id}/cancel")
async def cancel_queue_item(
    item_id: int,
    db: AsyncSession = Depends(get_db),
    auth_result: tuple[User | None, bool] = Depends(
        require_ownership_permission(
            Permission.QUEUE_UPDATE_ALL,
            Permission.QUEUE_UPDATE_OWN,
        )
    ),
):
    """Cancel a pending queue item."""
    user, can_modify_all = auth_result

    item = await lock_queue_item(db, item_id)
    if not item:
        raise HTTPException(404, "Queue item not found")

    # Ownership check
    if not can_modify_all:
        if item.created_by_id != user.id:
            raise HTTPException(403, "You can only cancel your own queue items")

    if item.status == "preheating":
        await abort_heat_soak(db, item, "Heat soak cancelled by user", status="cancelled")
        return {"message": "Heat soak cancelled"}

    if item.status not in ("pending",):
        raise HTTPException(400, f"Cannot cancel item with status '{item.status}'")

    item.status = "cancelled"
    item.completed_at = datetime.now(timezone.utc)
    await db.commit()
    await ws_manager.send_queue_work_changed()

    from backend.app.services.print_scheduler import scheduler

    scheduler.cancel_inflight(item_id)

    logger.info("Cancelled queue item %s", item_id)
    return {"message": "Queue item cancelled"}


@router.post("/{item_id}/stop")
async def stop_queue_item(
    item_id: int,
    db: AsyncSession = Depends(get_db),
    auth_result: tuple[User | None, bool] = Depends(
        require_ownership_permission(
            Permission.QUEUE_UPDATE_ALL,
            Permission.QUEUE_UPDATE_OWN,
        )
    ),
):
    """Stop an actively dispatching or printing queue item.

    Ownership-scoped (#1625-followup): callers with QUEUE_UPDATE_OWN can stop
    their own items; callers with QUEUE_UPDATE_ALL can stop any item. Mirrors
    the /cancel shape. Pre-fix this required QUEUE_UPDATE_ALL — Operators
    holding only _OWN saw the Stop button in the queue UI but got 403 on click.
    """

    from backend.app.services.printer_manager import printer_manager

    user, can_modify_all = auth_result

    item = await lock_queue_item(db, item_id)
    if not item:
        raise HTTPException(404, "Queue item not found")

    # Ownership check — mirrors /cancel. Ownerless items (created_by_id IS NULL)
    # require _ALL: stop is destructive and an _OWN holder can't claim "they
    # own it" the way /start does (#1670).
    if not can_modify_all and user is not None:
        if item.created_by_id is None or item.created_by_id != user.id:
            raise HTTPException(403, "You can only stop your own queue items")

    if item.status == "preheating" or (
        item.status == "dispatching" and item.chamber_heat_soak and not item.dispatch_subtask_id
    ):
        await abort_heat_soak(db, item, "Heat soak stopped by user", status="cancelled")
        return {"message": "Heat soak stopped"}

    if item.status not in ("dispatching", "printing"):
        raise HTTPException(
            400,
            f"Can only stop items that are dispatching or printing, current status: '{item.status}'",
        )

    # Capture values we need for background task
    printer_id = item.printer_id
    auto_off_after = item.auto_off_after

    # Try to send stop command to printer
    stop_sent = False
    try:
        stop_sent = printer_manager.stop_print(printer_id)
        if not stop_sent:
            logger.warning("stop_print returned False for printer %s - printer may not be connected", printer_id)
    except Exception as e:
        logger.error("Error sending stop command for queue item %s: %s", item_id, e)

    # Mark this printer as user-stopped BEFORE the first await so that if the
    # MQTT on_print_complete callback fires during the db.commit() yield the flag
    # is already set and the "failed" status will be correctly overridden to
    # "cancelled" (preventing a spurious "print failed" notification).
    try:
        from backend.app.main import mark_printer_stopped_by_user

        mark_printer_stopped_by_user(printer_id, queue_item_id=item.id)
    except Exception as _mark_err:
        logger.warning("Failed to mark printer %s as user-stopped: %s", printer_id, _mark_err)

    # Update queue item status regardless - if printer is off, print is already stopped
    item.status = "cancelled"
    item.completed_at = datetime.now(timezone.utc)
    item.error_message = "Stopped by user" if stop_sent else "Stopped by user (printer was offline)"
    await db.commit()
    await ws_manager.send_queue_work_changed()

    from backend.app.main import unregister_expected_print

    unregister_expected_print(printer_id)

    if item.chamber_heat_soak:
        item = await lock_queue_item(db, item_id)
        await abort_heat_soak(db, item, item.error_message, status="cancelled")

    logger.info("Stopped printing queue item %s (stop command sent: %s)", item_id, stop_sent)

    # Schedule power-off if the queue item opted in. Delegates to the smart-plug
    # manager so the off honours each plug's configured strategy (time delay or
    # temperature threshold), is cancelled if the printer starts printing again,
    # and never cuts power on a loaded print (#1890). Previously an inline block
    # hardcoded a 50°C / 600s cooldown wait and powered off on the timeout
    # regardless of print state.
    if auto_off_after:
        from backend.app.services.smart_plug_manager import smart_plug_manager

        try:
            await smart_plug_manager.schedule_off_after_queue_job(printer_id, db)
        except Exception as e:
            logger.warning("Auto-off: Failed to schedule power-off for printer %s: %s", printer_id, e)

    return {"message": "Print stopped" if stop_sent else "Queue item cancelled (printer was offline)"}


@router.post("/{item_id}/skip-heat-soak")
async def skip_queue_item_heat_soak(
    item_id: int,
    db: AsyncSession = Depends(get_db),
    auth_result: tuple[User | None, bool] = Depends(
        require_ownership_permission(
            Permission.QUEUE_UPDATE_ALL,
            Permission.QUEUE_UPDATE_OWN,
        )
    ),
):
    """Skip the active heat-soak stage and return the item to dispatchable state."""
    user, can_modify_all = auth_result

    item = await lock_queue_item(db, item_id)
    if not item:
        raise HTTPException(404, "Queue item not found")

    if not can_modify_all and user is not None:
        if item.created_by_id is None or item.created_by_id != user.id:
            raise HTTPException(403, "You can only update your own queue items")

    if item.status != "preheating":
        raise HTTPException(400, f"Can only skip heat soak for preheating items, current status: '{item.status}'")

    await skip_heat_soak(db, item)
    from backend.app.services.print_scheduler import scheduler

    scheduler.wake()
    logger.info("Skipped heat soak for queue item %s", item_id)
    return {"message": "Heat soak skipped"}


@router.post("/{item_id}/start")
async def start_queue_item(
    item_id: int,
    skip_filament_check: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    auth_result: tuple[User | None, bool] = Depends(
        require_ownership_permission(
            Permission.QUEUE_UPDATE_ALL,
            Permission.QUEUE_UPDATE_OWN,
        )
    ),
):
    """Manually start a staged (manual_start) queue item.

    Ownership-scoped (#1625-followup): callers with QUEUE_UPDATE_OWN can
    start their own items + claim ownership of NULL-owner items (VP-uploaded
    items arrive unattributed per #1670). Callers with QUEUE_UPDATE_ALL can
    start any item. Pre-fix this required QUEUE_UPDATE_OWN with no ownership
    check, so _OWN holders could start anyone's queue items via direct API.

    Clears the manual_start flag so the scheduler picks it up. When
    ``skip_filament_check`` is false (the default) the live filament
    deficit (#1496) is checked first — if the assigned spool can't satisfy
    a slot's required grams, the route returns ``409`` with the deficit
    payload so the caller can show a confirm dialog and retry with
    ``skip_filament_check=true``.
    """
    user, can_modify_all = auth_result

    result = await db.execute(
        select(PrintQueueItem)
        .options(
            selectinload(PrintQueueItem.archive),
            selectinload(PrintQueueItem.printer),
            selectinload(PrintQueueItem.library_file),
            selectinload(PrintQueueItem.variants).selectinload(PrintQueueVariant.library_file),
        )
        .where(PrintQueueItem.id == item_id)
    )
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(404, "Queue item not found")

    # Ownership check — softer than /cancel because /start is the entry point
    # for #1670's VP-import flow: an unowned item is claimable by the first
    # _OWN holder who clicks ▶, and the route below credits them as owner.
    # An item with a DIFFERENT owner → 403.
    if not can_modify_all and user is not None:
        if item.created_by_id is not None and item.created_by_id != user.id:
            raise HTTPException(403, "You can only start your own queue items")

    if item.status != "pending":
        raise HTTPException(400, f"Can only start pending items, current status: '{item.status}'")

    # Live deficit check — re-evaluated against current spool state, so a
    # spool swap between scheduler flagging and the user clicking ▶ clears
    # the block automatically.
    if not skip_filament_check:
        # The deficit follows the trays the matcher would pick right now, the same ones dispatch
        # assigns, so it is computed against the live mapping rather than the stored column.
        mapping = None
        if item.printer_id is not None:
            slots = await job_slots(
                db,
                archive_id=item.archive_id,
                library_file_id=item.library_file_id,
                plate_id=item.plate_id,
                filament_overrides=item.filament_overrides,
            )
            mapping, _reason = await assign_trays(db, item.printer_id, slots)
        deficit = await compute_deficit_for_queue_item(db, item, mapping=mapping or [])
        if deficit:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "insufficient_filament",
                    "deficit": [d.to_dict() for d in deficit],
                },
            )

    # Print Anyway / no deficit: clear the flags and let the scheduler dispatch.
    item.manual_start = False
    item.filament_short = False
    # Persist the user's "Print Anyway" decision so the scheduler does not
    # immediately re-flag this item on the next tick (#1698-followup). The
    # pre-fix behaviour bounced between "user said anyway" and
    # "scheduler re-blocked on same deficit" forever.
    if skip_filament_check:
        item.skip_filament_check = True
    # Credit the clicker as the item's owner when no prior owner is set —
    # VP-uploaded queue items arrive over FTP unattributed, so without this
    # the print log's User column stays blank even when auth is on
    # (#1670). An item that already has a creator (UI-added queue items)
    # keeps that attribution; the dispatcher is not promoted over the
    # original uploader.
    if user is not None and item.created_by_id is None:
        item.created_by_id = user.id
    await db.commit()
    await ws_manager.send_queue_work_changed()
    await db.refresh(item, ["archive", "printer", "library_file", "created_by"])

    logger.info(
        "Manually started queue item %s (cleared manual_start; skip_filament_check=%s)",
        item_id,
        skip_filament_check,
    )
    return _enrich_response(item)
