from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, Field, PlainSerializer, StrictInt, model_validator


# Custom serializer to ensure UTC datetimes have Z suffix
def serialize_utc_datetime(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    # Add Z suffix to indicate UTC
    return dt.isoformat() + "Z"


UTCDatetime = Annotated[datetime | None, PlainSerializer(serialize_utc_datetime)]


# Job-level matching fields removed in #446, with what replaces each. A request that still sends one
# is rejected (422) instead of being silently ignored, so a script that relied on it finds out.
REMOVED_MATCH_FIELDS: dict[str, str] = {
    "ams_mapping": "set `pinned_tray_id` on the slot in `filament_overrides` instead",
    "force_color_match": ("set `force_color_match` and `force_series_match` per slot in `filament_overrides` instead"),
    "required_filament_types": "it is no longer accepted: the types come from the file's sliced filaments",
}

# Fields removed from each entry of `filament_overrides`, with the message that names the replacement.
REMOVED_OVERRIDE_FIELDS: dict[str, str] = {
    "color_name": "colours are named from the sliced file and the shared series lookup, so a name is not sent per slot",
}


class RejectRemovedMatchFields(BaseModel):
    """Base for request bodies that used to take the job-level matching fields: rejects them with a 422."""

    @model_validator(mode="before")
    @classmethod
    def _reject_removed_match_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            found = [name for name in REMOVED_MATCH_FIELDS if name in data]
            if found:
                raise ValueError(
                    "Removed job-level field(s): "
                    + "; ".join(f"`{name}` ({REMOVED_MATCH_FIELDS[name]})" for name in found)
                )
        return data


class FilamentOverride(BaseModel):
    """A client-supplied per-slot material override for a queued print.

    This is intentionally a concrete schema rather than ``dict``.  Queue
    creation merges these values with sliced-file metadata and calls string
    helpers on ``type`` and ``color``; accepting arbitrary JSON here let a
    malformed client request escape as an unhandled 500.
    """

    @model_validator(mode="before")
    @classmethod
    def _reject_removed_override_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            found = [name for name in REMOVED_OVERRIDE_FIELDS if name in data]
            if found:
                raise ValueError(
                    "Removed `filament_overrides` field(s): "
                    + "; ".join(f"`{name}` ({REMOVED_OVERRIDE_FIELDS[name]})" for name in found)
                )
        return data

    slot_id: int = Field(gt=0)
    type: str = Field(min_length=1)
    color: str = Field(min_length=1)
    # The series ID (``tray_info_idx``) of the chosen filament, e.g. ``GFA01`` for Bambu PLA Matte; ``""`` for
    # a loaded filament that reports none, which Match Series cannot match. Omitted keeps the sliced series.
    tray_info_idx: str | None = None
    # Kept deliberately untyped at the HTTP boundary so the queue service can
    # preserve its established 400 response for invalid values (rather than
    # coercing ``0``/``"false"`` to bool).  ``build_queue_filament_overrides``
    # is the single validation point for this policy field. A missing flag means on.
    force_color_match: Any = None
    # Same policy as ``force_color_match``. When absent it defaults to on,
    # independently of the colour flag.
    force_series_match: Any = None
    # A tray picked by hand (global tray ID). Always honoured when present; validated as a strict
    # integer by ``build_queue_filament_overrides``.
    pinned_tray_id: Any = None


class FilamentMatchSlot(BaseModel):
    """Per-slot checks and manual tray for a filament match preview."""

    slot_id: int = Field(gt=0)
    force_color_match: bool = True
    force_series_match: bool = True
    # Global tray ID picked by hand; always honoured, same material family only. Strict like the
    # queue writes: a string, a bool or a negative number is a 422, not a silently different pick.
    pinned_tray_id: StrictInt | None = Field(default=None, ge=0)


class FilamentMatchRequest(BaseModel):
    """Which file, plate and printer to preview the filament match for."""

    printer_id: int
    archive_id: int | None = None
    library_file_id: int | None = None
    plate_id: int | None = None
    slots: list[FilamentMatchSlot] = []

    @model_validator(mode="after")
    def _validate_source(self) -> "FilamentMatchRequest":
        if (self.archive_id is None) == (self.library_file_id is None):
            raise ValueError("Provide exactly one of archive_id or library_file_id")
        return self


class FilamentMatchTray(BaseModel):
    global_tray_id: int
    label: str  # "{series} {colour name}", from services/filament_label.label_fields
    series: str = ""
    colour_name: str | None = None  # the series' own name for the colour; None when it has none
    colour_name_reason: Literal["generic", "unknown_series", "not_listed"] | None = None
    color: str  # #RRGGBB, or #RRGGBBAA when the printer reports an alpha byte
    tray_info_idx: str
    extruder_id: int | None = None


class FilamentMatchSlotResult(BaseModel):
    slot_id: int
    tray: FilamentMatchTray | None = None  # None when no tray passes the slot's checks
    # The trays a manual pin may offer for this slot, from the matcher's pin rule: the slot's material
    # family. The tray picker lists exactly these.
    eligible_trays: list[FilamentMatchTray] = []


class FilamentMatchResponse(BaseModel):
    slots: list[FilamentMatchSlotResult]
    ams_mapping: list[int] | None = None  # position slot_id - 1, value the global tray ID or -1


def _coerce_tristate(v: object) -> object:
    """Map legacy on/off booleans onto the tri-state calibration options.

    bed_levelling / flow_cali / nozzle_offset_cali were plain booleans before we
    added BambuStudio's third "auto" state (skip if recently done). Rows and API
    payloads created under the old scheme carry bool / 0-1 int / "true"/"false";
    coerce them so old clients and un-migrated rows still validate. getValueInt
    parity: off=0, on=1, auto=2.
    """
    if isinstance(v, bool):
        return "on" if v else "off"
    if isinstance(v, int):
        return {0: "off", 1: "on", 2: "auto"}.get(v, v)
    if isinstance(v, str):
        low = v.strip().lower()
        if low in ("true", "1"):
            return "on"
        if low in ("false", "0"):
            return "off"
    return v


# Tri-state calibration option: "auto" (printer decides / skip if recent),
# "on" (force every print), "off" (never). Mirrors BambuStudio's ops_auto.
TriState = Annotated[Literal["off", "on", "auto"], BeforeValidator(_coerce_tristate)]


class QueueVariantCreate(RejectRemovedMatchFields):
    """One candidate file for a cross-model queue item (#671).

    Per-file rather than per-item because the settings genuinely differ between
    candidates: an H2C slice is dual-nozzle and will not share slot count, AMS
    mapping or nozzle mapping with the H2S slice of the same model.

    ``target_model`` is normally omitted and read from the file's own
    ``sliced_for_model``; supply it only for a legacy 3MF that declares none.
    """

    library_file_id: int
    target_model: str | None = None
    plate_id: int | None = None
    nozzle_mapping: list[int] | None = None
    filament_overrides: list[FilamentOverride] | None = None


class PrintQueueItemCreate(RejectRemovedMatchFields):
    printer_id: int | None = None  # None = unassigned, user assigns later
    target_model: str | None = None  # Target printer model (mutually exclusive with printer_id)
    target_location: str | None = None  # Target location filter (only used with target_model)
    filament_overrides: list[FilamentOverride] | None = None  # Per-slot filament settings (flags, manual tray pick)
    # Either archive_id OR library_file_id must be provided
    archive_id: int | None = None
    library_file_id: int | None = None
    scheduled_time: datetime | None = None  # None = ASAP (next when idle)
    require_previous_success: bool = False
    auto_off_after: bool = False  # Power off printer after print completes
    manual_start: bool = False  # Requires manual trigger to start (staged)
    chamber_heat_soak: bool = False
    heat_soak_temperature: int = Field(default=60, ge=30, le=60, strict=True)
    heat_soak_minutes: int = Field(default=30, ge=1, le=120, strict=True)
    wait_for_drying_complete: bool = False  # Leave active drying running and wait for it to finish
    insert_at_top: bool = False  # Insert ahead of other pending items in the same queue scope
    insert_position: int | None = None  # 1-indexed insertion position for priority queueing
    # Persistent "Print Anyway" acknowledgement (#1698-followup). When set,
    # PrintModal already showed the deficit warning and the user confirmed,
    # so the scheduler does not re-flag this item on the next tick.
    skip_filament_check: bool = False
    # Plate ID for multi-plate 3MF files (1-indexed, None = auto-detect/plate 1)
    plate_id: int | None = None
    # Print options. bed_levelling / flow_cali / nozzle_offset_cali are tri-state
    # (off/on/auto), defaulting to "auto" to match BambuStudio. vibration_cali /
    # layer_inspect / timelapse stay on/off (BambuStudio exposes no auto for them).
    bed_levelling: TriState = "auto"
    flow_cali: TriState = "auto"
    vibration_cali: bool = True
    layer_inspect: bool = False
    timelapse: bool = False
    use_ams: bool = True
    # Nozzle offset calibration — dual-nozzle printers only (#1682). The MQTT
    # layer ignores the value on single-nozzle printers so the wire stays "skip".
    nozzle_offset_cali: TriState = "auto"
    # Auto-print G-code injection
    gcode_injection: bool = False
    # Quantity creates this many independent queue items.
    quantity: int = 1
    # Project to associate the resulting archive with
    project_id: int | None = None
    # Cross-model alternatives (#671): several sliced files, one job, whichever
    # printer frees up first. Mutually exclusive with printer_id (a specific
    # printer defeats the purpose) and with archive_id/library_file_id (the
    # candidates ARE the files). The scheduler resolves one onto the row at
    # dispatch, after which the item is an ordinary single-file job.
    variants: list[QueueVariantCreate] | None = None

    @model_validator(mode="after")
    def _validate_source(self) -> "PrintQueueItemCreate":
        """A queue item has one durable print source, never two or neither."""
        if self.archive_id is not None and self.library_file_id is not None:
            raise ValueError("Only one of archive_id or library_file_id may be provided")
        return self


class PrintQueueItemUpdate(RejectRemovedMatchFields):
    printer_id: int | None = None
    target_model: str | None = None  # Target printer model (mutually exclusive with printer_id)
    target_location: str | None = None  # Target location filter (only used with target_model)
    filament_overrides: list[FilamentOverride] | None = None  # Per-slot filament settings (flags, manual tray pick)
    position: int | None = None
    scheduled_time: datetime | None = None
    require_previous_success: bool | None = None
    auto_off_after: bool | None = None
    manual_start: bool | None = None
    # "Print Anyway" acknowledged from the edit dialog's filament warning
    skip_filament_check: bool | None = None
    chamber_heat_soak: bool = False
    heat_soak_temperature: int = Field(default=60, ge=30, le=60, strict=True)
    heat_soak_minutes: int = Field(default=30, ge=1, le=120, strict=True)
    wait_for_drying_complete: bool | None = None
    plate_id: int | None = None
    # Print options
    bed_levelling: TriState | None = None
    flow_cali: TriState | None = None
    vibration_cali: bool | None = None
    layer_inspect: bool | None = None
    timelapse: bool | None = None
    use_ams: bool | None = None
    nozzle_offset_cali: TriState | None = None
    # Auto-print G-code injection
    gcode_injection: bool | None = None
    # H2C dual-nozzle-rack slicer pick (#1780). list[int] per-filament
    # physical nozzle position IDs from BambuStudio's project_file MQTT
    # body; sent back to the printer verbatim on dispatch.
    nozzle_mapping: list[int] | None = None


class QueueVariantSummary(BaseModel):
    """One candidate on a cross-model queue item, for display (#671)."""

    library_file_id: int
    filename: str
    target_model: str
    position: int


class PrintQueueItemResponse(BaseModel):
    id: int
    printer_id: int | None  # None = unassigned
    target_model: str | None = None  # Target printer model for model-based assignment
    target_location: str | None = None  # Target location filter for model-based assignment
    filament_overrides: list[dict] | None = None  # Per-slot filament settings (flags, manual tray pick)
    waiting_reason: str | None = None  # Why a model-based job hasn't started yet
    # False while the wait clears by itself (printer busy, upload slot, AMS
    # drying), so the queue only highlights jobs a person has to act on. Set
    # explicitly in the route from `waiting_reason` rather than `@computed_field`
    # (project policy).
    waiting_needs_action: bool = False
    archive_id: int | None  # None if library_file_id is set (archive created at print start)
    library_file_id: int | None  # For queue items from library files
    position: int
    scheduled_time: UTCDatetime
    require_previous_success: bool
    auto_off_after: bool
    manual_start: bool
    chamber_heat_soak: bool = False
    heat_soak_temperature: int = Field(default=60, ge=30, le=60, strict=True)
    heat_soak_minutes: int = Field(default=30, ge=1, le=120, strict=True)
    wait_for_drying_complete: bool = False
    # True when the dispatch scheduler last evaluated this item and the
    # assigned spool could not satisfy at least one slot's required grams
    # (#1496). Display-only — the ▶ click recomputes deficit against live
    # spool state.
    filament_short: bool = False
    # User has acknowledged "Print Anyway" — scheduler skips the deficit check
    # for this item (#1698-followup).
    skip_filament_check: bool = False
    plate_id: int | None = None  # Plate ID for multi-plate 3MF files
    # Print options
    bed_levelling: TriState = "auto"
    flow_cali: TriState = "auto"
    vibration_cali: bool = True
    layer_inspect: bool = False
    timelapse: bool = False
    use_ams: bool = True
    nozzle_offset_cali: TriState = "auto"
    status: Literal["pending", "preheating", "dispatching", "printing", "completed", "failed", "skipped", "cancelled"]
    preheat_started_at: UTCDatetime = None
    dispatched_at: UTCDatetime
    started_at: UTCDatetime
    completed_at: UTCDatetime
    error_message: str | None
    created_at: UTCDatetime

    # Nested info for UI (populated in route)
    archive_name: str | None = None
    archive_thumbnail: str | None = None
    # True when the linked archive has been soft-deleted (its files are gone
    # from disk). In that case the *archive_name* / *archive_thumbnail* /
    # downstream metadata fields are intentionally left None so the frontend
    # doesn't 404-storm the now-missing thumbnail / plates / plate-thumbnail
    # endpoints (#1348 follow-up). Frontends can render a "source deleted"
    # badge based on this flag.
    archive_deleted: bool = False
    library_file_name: str | None = None  # Name of library file (if library_file_id is set)
    library_file_thumbnail: str | None = None  # Thumbnail of library file
    printer_name: str | None = None
    print_time_seconds: int | None = None  # Estimated print time from archive or library file
    filament_used_grams: float | None = None  # Estimated print weight from archive or library file
    filament_type: str | None = None  # e.g. "PLA", "PETG" (from archive/library file)
    filament_color: str | None = None  # e.g. "#FFFFFF" (from archive/library file)
    layer_height: float | None = None  # e.g. 0.2 (from archive/library file)
    nozzle_diameter: float | None = None  # e.g. 0.4 (from archive/library file)
    sliced_for_model: str | None = None  # e.g. "P1S" (from archive/library file)
    # Build plate type (e.g. "Textured PEI Plate") so the user knows which
    # plate to mount on the printer (#1281). Per-plate accurate on multi-plate
    # 3MFs: when `plate_id` is set, the value is the matching plate's
    # `curr_bed_type` rather than the archive-level first-plate default.
    bed_type: str | None = None

    # User tracking (Issue #206)
    created_by_id: int | None = None
    created_by_username: str | None = None

    # Cross-model alternatives (#671), in priority order. Empty for every
    # ordinary item. Present until dispatch resolves one onto the row, after
    # which library_file_id / target_model name the candidate that actually ran.
    variants: list[QueueVariantSummary] = []

    # Auto-print G-code injection
    gcode_injection: bool = False
    # Legacy (pre-#237): set on direct-upload rows created before Temporary
    # Files existed. New rows never set it; removal is now by folder.
    cleanup_library_after_dispatch: bool = False

    # H2C dual-nozzle-rack slicer pick (#1780). Surface for any future
    # "edit print → choose nozzle" UI; null on every model except O1C2
    # uploads from BambuStudio.
    nozzle_mapping: list[int] | None = None

    class Config:
        from_attributes = True


class PrintQueueItemCreateResponse(PrintQueueItemResponse):
    """Queue creation response, including every row created by quantity."""

    created_queue_item_ids: list[int]


class PrintQueueReorderItem(BaseModel):
    id: int
    position: int


class PrintQueueReorder(BaseModel):
    items: list[PrintQueueReorderItem]

    @model_validator(mode="after")
    def _validate_positions_unique(self) -> "PrintQueueReorder":
        """Reject reorder requests with duplicate positions in the payload
        (#1625-followup).

        The /reorder route is the drag-drop renumber path on the queue UI;
        a well-behaved client sends a contiguous renumbering of a single
        printer's pending queue. A buggy client that sends two items at
        the same position would leave the queue in an inconsistent state
        (scheduler's ORDER BY (printer_id, position) ties get broken by
        physical row order). Fail closed at the schema boundary so the
        bug is caught before any DB mutation.

        Uniqueness is enforced WITHIN THE PAYLOAD only — cross-printer
        reorders that intentionally share positions across different
        printer queues are a non-goal of the drag-drop UI, so this is the
        right scope.
        """
        positions = [it.position for it in self.items]
        if len(positions) != len(set(positions)):
            duplicates = sorted({p for p in positions if positions.count(p) > 1})
            raise ValueError(f"Duplicate positions in reorder request: {duplicates}")
        return self


class PrintQueueBulkUpdate(BaseModel):
    """Bulk update multiple queue items with the same values."""

    item_ids: list[int]
    # Fields to update (all optional - only set fields are applied)
    printer_id: int | None = None
    scheduled_time: datetime | None = None
    require_previous_success: bool | None = None
    auto_off_after: bool | None = None
    manual_start: bool | None = None
    chamber_heat_soak: bool = False
    heat_soak_temperature: int = Field(default=60, ge=30, le=60, strict=True)
    heat_soak_minutes: int = Field(default=30, ge=1, le=120, strict=True)
    wait_for_drying_complete: bool | None = None
    # Print options
    bed_levelling: TriState | None = None
    flow_cali: TriState | None = None
    vibration_cali: bool | None = None
    layer_inspect: bool | None = None
    timelapse: bool | None = None
    use_ams: bool | None = None
    nozzle_offset_cali: TriState | None = None
    # Auto-print G-code injection
    gcode_injection: bool | None = None


class PrintQueueBulkUpdateResponse(BaseModel):
    """Response for bulk update operation."""

    updated_count: int
    skipped_count: int  # Items that were not pending
    message: str


class QueueHold(BaseModel):
    """Whether the queue-wide hold is on."""

    held: bool
