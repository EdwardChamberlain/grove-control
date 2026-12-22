"""Filament matching for the queue: slots, loaded trays, fit and tray assignment.

This is the one place that turns a sliced job and a printer's live status into an answer.
``filament_matcher`` stays the pure yes/no matcher; this module feeds it:

- ``job_slots``: the job's slots from its 3MF plus the per-slot settings in ``filament_overrides``
  (Match Series and Match Colour, and an optional ``pinned_tray_id``). A missing flag means the check is on.
- ``build_loaded_trays``: the trays loaded on a printer, keeping the alpha byte, the nozzle ID
  (Ext-L is the left nozzle, Ext-R the right) and the filament preset ID.
- ``check_fit``: the queue's question, "can this printer take this job?", answered with a hold text
  or ``None``. It never assigns anything. The nozzle comes first (``Nozzle not available: 0.4 mm``:
  the sliced diameter must be mounted or in an H2C rack position, compared after rounding to
  0.01 mm, and unknown data passes), then the filament (every slot needs a tray; the hold names the
  level that failed: ``Series not available: ...`` for slots matching on series and
  ``Material not available: ...`` for slots matching on material only).
- ``assign_trays``: dispatch's question, "which tray feeds each slot?", from the live trays.
- ``preview_match``: the print dialog's answer, through the same code as dispatch.

A pin is always honoured when present: it must exist, be the slot's material family and not be used
by another slot, otherwise the slot has no tray and the job is held with the normal hold text.
A job whose slots cannot be determined (no readable 3MF and no stored per-slot settings) is held
with ``REQUIREMENTS_UNAVAILABLE`` rather than dispatched unverified.
"""

import asyncio
import json
import logging
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.core.config import settings
from backend.app.models.archive import PrintArchive
from backend.app.models.library import LibraryFile
from backend.app.models.settings import Settings
from backend.app.models.spool_assignment import SpoolAssignment
from backend.app.models.spoolman_slot_assignment import SpoolmanSlotAssignment
from backend.app.services.filament_label import resolve_label
from backend.app.services.filament_matcher import (
    JobSlot,
    SlotMatch,
    Tray,
    build_ams_mapping,
    eligible_trays,
    match_slots,
)
from backend.app.services.printer_manager import printer_manager
from backend.app.services.queue_waiting import PRINTER_STATUS_UNAVAILABLE_MESSAGE

logger = logging.getLogger(__name__)

# Hold texts for a job whose slots have no tray on the printer; see ``fit_reason``. The prefix
# names the level the slot matches on: the series ID, or (with Match Series off) the material.
SERIES_UNAVAILABLE_PREFIX = "Series not available:"
MATERIAL_UNAVAILABLE_PREFIX = "Material not available:"
# Hold text for a job whose slots cannot be determined at all: the 3MF cannot be read and there
# are no stored per-slot settings. Such a job is never dispatched unverified.
REQUIREMENTS_UNAVAILABLE = "Filament requirements unavailable"
# The same hold when the file is readable but declares no filament at all.
NO_FILAMENT_INFO = f"{REQUIREMENTS_UNAVAILABLE}: no filament information in file"
# Dispatch could not read the printer's status. Cleared by the next fit check.
PRINTER_STATUS_UNAVAILABLE = PRINTER_STATUS_UNAVAILABLE_MESSAGE
# Hold text for a job sliced for a nozzle size the printer does not have.
NOZZLE_UNAVAILABLE_PREFIX = "Nozzle not available:"
# Every waiting reason this module writes. The queue clears only these on a successful fit, so
# drying, busy and other holds are left to the gates that own them.
_FIT_REASON_PREFIXES = (
    NOZZLE_UNAVAILABLE_PREFIX,
    SERIES_UNAVAILABLE_PREFIX,
    MATERIAL_UNAVAILABLE_PREFIX,
    REQUIREMENTS_UNAVAILABLE,
    PRINTER_STATUS_UNAVAILABLE,
)

# H2C tool-changer dock positions reported by ``device.nozzle.info``. The same payload contains
# hotends under ids 0/1, so the ids are kept here rather than read from a printer-model registry.
_RACK_NOZZLE_IDS: frozenset[int] = frozenset(range(16, 22))
_EMPTY_NOZZLE_SERIAL = "N/A"


def is_fit_reason(reason: str | None) -> bool:
    """Whether a waiting reason is a job-fit hold, the only kind the fit check may clear."""
    return bool(reason) and reason.startswith(_FIT_REASON_PREFIXES)


def parse_nozzle_diameter(raw) -> float | None:
    """Return a positive nozzle diameter, or ``None`` for unknown values."""
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _nozzle_info_by_id(status) -> dict[int, dict]:
    """Index the H2 ``nozzle.info`` telemetry by its physical nozzle id."""
    by_id: dict[int, dict] = {}
    for entry in getattr(status, "nozzle_rack", None) or []:
        if not isinstance(entry, dict):
            continue
        try:
            by_id[int(entry.get("id"))] = entry
        except (TypeError, ValueError):
            continue
    return by_id


def _nozzle_is_mounted(entry: dict | None) -> bool:
    """Conservatively determine whether an H2 hotend entry has a nozzle.

    H2 firmware can retain the previous diameter after a hotend has parked its
    nozzle.  Only the explicit ``serial_number=N/A`` plus a zero temperature
    rating identifies that state; incomplete telemetry must remain fail-safe.
    """
    if entry is None:
        return True
    serial = str(entry.get("serial_number") or "").strip().upper()
    if serial != _EMPTY_NOZZLE_SERIAL:
        return True
    try:
        max_temp = float(entry.get("max_temp") or 0)
    except (TypeError, ValueError):
        return True
    return max_temp > 0


def installed_nozzle_diameters(status) -> list[float]:
    """Parse the mounted hotend diameters from a PrinterState (#1899).

    Returns the diameters the printer actually reports (e.g. [0.4] single-nozzle,
    [0.4, 0.6] dual-nozzle), skipping the empty-string defaults that populate a
    NozzleInfo before MQTT fills it in. An empty list means "the printer hasn't
    told us its nozzle hardware": callers treat that as unknown, never as a mismatch.
    """
    info = _nozzle_info_by_id(status)
    diameters: list[float] = []
    for index, nozzle in enumerate(getattr(status, "nozzles", None) or []):
        value = parse_nozzle_diameter(getattr(nozzle, "nozzle_diameter", "") or "")
        if value is not None and _nozzle_is_mounted(info.get(index)):
            diameters.append(value)
    return diameters


def rack_nozzle_diameters(status) -> list[float]:
    """Return positive diameters currently parked in H2C rack slots."""
    diameters: list[float] = []
    for nozzle_id, entry in sorted(_nozzle_info_by_id(status).items()):
        if nozzle_id not in _RACK_NOZZLE_IDS:
            continue
        value = parse_nozzle_diameter(entry.get("diameter") or entry.get("nozzle_diameter"))
        if value is not None:
            diameters.append(value)
    return diameters


def nozzle_hold_reason(sliced_nozzle, status) -> str | None:
    """``Nozzle not available: 0.4 mm`` when no reachable nozzle matches the slice, else ``None``.

    Reachable nozzles are the mounted hotends plus H2C rack positions; on dual-nozzle printers
    either hotend passes. Sizes are compared by equality after rounding to 0.01 mm. Unknown data
    never holds a job: no sliced diameter, or a printer that has not reported its nozzles.
    """
    sliced = parse_nozzle_diameter(sliced_nozzle)
    reachable = [*installed_nozzle_diameters(status), *rack_nozzle_diameters(status)]
    if sliced is None or not reachable:
        return None
    sliced = round(sliced, 2)
    if any(round(d, 2) == sliced for d in reachable):
        return None
    return f"{NOZZLE_UNAVAILABLE_PREFIX} {sliced:g} mm"


def sliced_nozzle_diameter(archive, library_file) -> float | None:
    """The nozzle diameter a 3MF was sliced for, from whichever source holds it."""
    if archive is not None:
        return parse_nozzle_diameter(archive.nozzle_diameter)
    if library_file is not None and library_file.file_metadata:
        return parse_nozzle_diameter(library_file.file_metadata.get("nozzle_diameter"))
    return None


async def job_sliced_nozzle(db: AsyncSession, *, archive_id: int | None, library_file_id: int | None) -> float | None:
    """``sliced_nozzle_diameter`` for a job known only by its ids (dispatch)."""
    archive = library_file = None
    if archive_id:
        archive = (await db.execute(select(PrintArchive).where(PrintArchive.id == archive_id))).scalar_one_or_none()
    elif library_file_id:
        library_file = (
            await db.execute(LibraryFile.active().where(LibraryFile.id == library_file_id))
        ).scalar_one_or_none()
    return sliced_nozzle_diameter(archive, library_file)


def fts_installed(status) -> bool:
    # Filament Track Switch (FTS): when installed it routes any AMS slot to either
    # extruder, so the matcher's nozzle position check must not apply. Otherwise a
    # print on one nozzle can't use a spool loaded in an AMS on the *other* nozzle
    # (the H2C + FTS wrong-filament bug, #2186).
    return bool(getattr(getattr(status, "fila_switch", None), "installed", False))


def normalize_tray_color(color: str | None) -> str:
    """Normalize color to #RRGGBB, or #RRGGBBAA when the printer reports an alpha byte.

    The alpha byte matters: a clear spool (alpha 00) is not the same as a black one.
    """
    if not color:
        return "#808080"
    hex_color = color.replace("#", "")[:8]
    return f"#{hex_color}"


def build_loaded_trays(status) -> list[dict]:
    """Build list of loaded filaments from printer status.

    Args:
        status: PrinterState from printer_manager

    Returns:
        List of loaded filament dicts with type, color, ams_id, tray_id, global_tray_id
    """
    filaments = []

    # Get ams_extruder_map for dual-nozzle printers (H2D, H2D Pro)
    ams_extruder_map = status.raw_data.get("ams_extruder_map", {})

    # Parse AMS units from raw_data
    ams_data = status.raw_data.get("ams", [])
    for ams_unit in ams_data:
        ams_id = int(ams_unit.get("id", 0))
        trays = ams_unit.get("tray", [])
        is_ht = len(trays) == 1  # AMS-HT has single tray

        for tray in trays:
            tray_type = tray.get("tray_type")
            if tray_type:
                tray_id = int(tray.get("id", 0))
                tray_color = tray.get("tray_color", "")
                # tray_info_idx identifies the specific spool (e.g., "GFA00", "P4d64437")
                tray_info_idx = tray.get("tray_info_idx", "")
                # Normalize color: add hash, keep the alpha byte
                color = normalize_tray_color(tray_color)
                # Calculate global tray ID
                # AMS-HT units have IDs starting at 128 with a single tray
                global_tray_id = ams_id if ams_id >= 128 else ams_id * 4 + tray_id

                filaments.append(
                    {
                        "type": tray_type,
                        "color": color,
                        "tray_info_idx": tray_info_idx,
                        "ams_id": ams_id,
                        "tray_id": tray_id,
                        "is_ht": is_ht,
                        "is_external": False,
                        "global_tray_id": global_tray_id,
                        "extruder_id": ams_extruder_map.get(str(ams_id)),
                        "remain": tray.get("remain", -1),
                    }
                )

    # Check external spool(s) (vt_tray is a list)
    for idx, vt in enumerate(status.raw_data.get("vt_tray") or []):
        if vt.get("tray_type"):
            color = normalize_tray_color(vt.get("tray_color", ""))
            tray_id = int(vt.get("id", 254))
            filaments.append(
                {
                    "type": vt["tray_type"],
                    "color": color,
                    "tray_info_idx": vt.get("tray_info_idx", ""),
                    "ams_id": -1,
                    "tray_id": idx,
                    "is_ht": False,
                    "is_external": True,
                    "global_tray_id": tray_id,
                    "extruder_id": (255 - tray_id) if ams_extruder_map else None,
                    "remain": vt.get("remain", -1),
                }
            )

    return filaments


def slot_priority(ams_id: int | None, tray_id: int | None) -> int:
    """Deterministic slot-position tie-breaker for the prefer-lowest sort.

    Three bands, matched to the emission order in ``build_loaded_trays``
    so a tied sort produces the same physical-position order the pre-#1508
    stable sort did (preserves the regression-free baseline):

    - Regular AMS (``ams_id`` 0..7): ``ams_id * 4 + tray_id`` → 0..31
    - AMS-HT (``ams_id`` >= 128, single tray): ``1000 + (ams_id - 128) * 4``
    - External / VT (``ams_id`` < 0, or ``None``): ``10_000``

    Banding ensures regular AMS < AMS-HT < external on ties, regardless of
    what the raw ``ams_id`` happens to be (in particular, ``ams_id = -1``
    for VT must NOT sort to a negative number or it would beat AMS slot 0).
    """
    if ams_id is None or ams_id < 0:
        return 10_000
    if ams_id >= 128:
        return 1_000 + (ams_id - 128) * 4 + (tray_id or 0)
    return ams_id * 4 + (tray_id or 0)


def prefer_lowest_sort_key(f: dict, overrides: dict[int, float] | None) -> tuple[int, float, int]:
    """Sort key for the "Prefer Lowest Remaining Filament" preference.

    Two-tier ordering: inventory-tracked spools always sort BEFORE
    non-tracked spools (the user has told us they care about these
    specifically), then ascending by remaining within each tier, then
    ascending by AMS slot position as the deterministic tie-breaker.

    Tiers are flagged by the first tuple element (0 = inventory-tracked,
    1 = MQTT-only / unknown). Cross-tier value comparisons never run
    because the tier flag dominates — which is what lets us mix grams
    (inventory) and percent (MQTT) without a unit conversion.

    Within the MQTT tier ``remain = -1`` (unknown) is mapped to 101 so
    spools the printer DOES know something about sort ahead of those
    it knows nothing about — preserves pre-#1508 behaviour for the
    no-inventory-binding case.

    Slot tie-breaker via ``slot_priority`` so regular AMS < AMS-HT <
    external on ties, matching the legacy emission-order stable sort.
    """
    gtid = f.get("global_tray_id")
    slot_order = slot_priority(f.get("ams_id"), f.get("tray_id"))
    if overrides and gtid in overrides:
        return (0, overrides[gtid], slot_order)
    remain = f.get("remain", -1)
    return (1, float(remain) if remain is not None and remain >= 0 else 101.0, slot_order)


async def _is_spoolman_mode(db: AsyncSession) -> bool:
    """Mirror of ``filament_deficit._is_spoolman_mode`` — kept private
    here to avoid making this module import-dependent on that private
    helper's signature."""
    try:
        from backend.app.api.routes.settings import get_setting

        v = await get_setting(db, "spoolman_enabled")
        return bool(v) and v.lower() == "true"
    except Exception:
        return False


async def build_inventory_remain_overrides(db: AsyncSession, printer_id: int, loaded: list[dict]) -> dict[int, float]:
    """Return ``{global_tray_id: remaining_grams}`` for AMS slots the user
    has bound to an inventory spool — Grove Control-side or Spoolman-side.

    The MQTT ``remain`` field on a tray is the printer firmware's
    RFID-decremented value, which has two limitations the "Prefer Lowest
    Remaining Filament" feature has been ignoring (#1508):

    - it's only meaningful for Bambu RFID spools; everything else reports
      ``-1`` (then clamped to a sentinel), so multiple non-RFID trays
      compare equal and the sort collapses to AMS-slot order — the user
      who's curating inventory weights gets the lower-slot pick instead
      of the lower-remaining pick;
    - even when set, it's the *printer's* counter, not Grove Control's
      ``label_weight - weight_used`` (internal mode) or Spoolman's
      ``remaining_weight`` (Spoolman mode) — the two diverge any time the
      user re-spools, swaps cardboard, or runs a print outside Grove Control.

    When the user has bound a spool to a slot, their own inventory
    tracking is authoritative; this helper surfaces that value so the
    sort can prefer it. Slots without a binding are absent from the
    returned map — the caller then falls back to MQTT ``remain`` for
    those, preserving the pre-#1508 behaviour for un-tracked spools.

    Returns an empty map on any failure (no inventory bindings, DB
    error, Spoolman unreachable). A best-effort lookup; "Prefer Lowest"
    is a preference, not a guarantee.
    """
    if not loaded:
        return {}
    # External / virtual-tray slots are tracked separately from AMS — skip
    # them so a VT-loaded spool doesn't accidentally inherit a tracked
    # AMS binding (the tables use ams_id 254/255 for VT, but the cross
    # match is fiddly and out of scope for this fix).
    tracked_slots = [(f["ams_id"], f["tray_id"], f["global_tray_id"]) for f in loaded if not f.get("is_external")]
    if not tracked_slots:
        return {}

    is_spoolman = await _is_spoolman_mode(db)
    overrides: dict[int, float] = {}

    if is_spoolman:
        result = await db.execute(select(SpoolmanSlotAssignment).where(SpoolmanSlotAssignment.printer_id == printer_id))
        assignments = list(result.scalars().all())
        by_slot = {(a.ams_id, a.tray_id): a.spoolman_spool_id for a in assignments}
        from backend.app.services.filament_deficit import _spoolman_remaining_grams

        for ams_id, tray_id, gtid in tracked_slots:
            spoolman_id = by_slot.get((ams_id, tray_id))
            if spoolman_id is None:
                continue
            grams = await _spoolman_remaining_grams(spoolman_id)
            if grams is not None:
                overrides[gtid] = grams
        return overrides

    # Internal inventory mode (default). selectinload matches the pattern
    # used elsewhere (inventory.py, spoolman.py routes) — a single query
    # plus an eager-loaded relationship rather than an explicit join, so
    # the row-attribute shape is exactly what those routes already rely on.
    result = await db.execute(
        select(SpoolAssignment)
        .options(selectinload(SpoolAssignment.spool))
        .where(SpoolAssignment.printer_id == printer_id)
    )
    assignments = list(result.scalars().all())
    by_slot = {(a.ams_id, a.tray_id): a.spool for a in assignments}
    for ams_id, tray_id, gtid in tracked_slots:
        spool = by_slot.get((ams_id, tray_id))
        if spool is None:
            continue
        label = float(spool.label_weight or 0)
        used = float(spool.weight_used or 0)
        overrides[gtid] = max(0.0, label - used)
    return overrides


async def job_requirements(
    db: AsyncSession,
    *,
    archive_id: int | None,
    library_file_id: int | None,
    plate_id: int | None,
    archive: PrintArchive | None = None,
    library_file: LibraryFile | None = None,
) -> list[dict] | None:
    """Resolve the 3MF behind a queue item or candidate and parse the per-slot
    filament requirements out of it. ``None`` when there is no file to read, ``[]`` when the file
    declares no filament. Thin DB-resolver wrapper around
    ``filament_requirements.extract_filament_requirements`` so the VP
    queue-mode write path (#1188) can reuse the same parser at upload
    time.

    A caller that already holds the ``archive`` or ``library_file`` row passes it to skip the
    lookup (a soft-deleted library file is treated as missing, as in the lookup). The parse is
    blocking file I/O, so it runs in a worker thread.
    """
    from backend.app.services.filament_requirements import extract_filament_requirements

    file_path: Path | None = None
    if archive_id:
        if archive is None:
            result = await db.execute(select(PrintArchive).where(PrintArchive.id == archive_id))
            archive = result.scalar_one_or_none()
        if archive:
            file_path = settings.base_dir / archive.file_path
    elif library_file_id:
        if library_file is None:
            result = await db.execute(LibraryFile.active().where(LibraryFile.id == library_file_id))
            library_file = result.scalar_one_or_none()
        elif library_file.deleted_at is not None:
            library_file = None
        if library_file:
            lib_path = Path(library_file.file_path)
            file_path = lib_path if lib_path.is_absolute() else settings.base_dir / library_file.file_path

    if not file_path or not file_path.exists():
        return None

    return await asyncio.to_thread(extract_filament_requirements, file_path, plate_id)


async def _prefer_lowest_enabled(db: AsyncSession) -> bool:
    result = await db.execute(select(Settings).where(Settings.key == "prefer_lowest_filament"))
    setting = result.scalar_one_or_none()
    return bool(setting) and setting.value.lower() == "true"


async def prefer_lowest_key(db: AsyncSession, printer_id: int, status, trays: list[dict]):
    """Tie-break key for the "Prefer Lowest Remaining Filament" setting, or None when it is off."""
    prefer_lowest = await _prefer_lowest_enabled(db)

    # Gate prefer_lowest on the printer's AMS Filament Backup state (#1766).
    # Without backup, the printer will not switch to a second spool when the
    # picked one runs out — so sorting toward the lowest leaves the print
    # at risk of running dry mid-job. None (unknown / A1 family) preserves
    # today's behaviour intentionally.
    if prefer_lowest and status.ams_filament_backup is False:
        logger.info("[prefer-lowest] skipped (AMS Backup OFF on printer %s)", printer_id)
        prefer_lowest = False
    if not prefer_lowest:
        return None

    # Surface Grove Control's inventory-side remaining for each slot that's bound to a
    # tracked spool, so the sort beats the MQTT-only blind spot (#1508).
    inventory_remain_overrides = await build_inventory_remain_overrides(db, printer_id, trays)
    return lambda tray: prefer_lowest_sort_key(tray, inventory_remain_overrides)


class JobSlots(list):
    """The job's slots. When empty, ``empty_reason`` says why the job cannot be verified."""

    empty_reason: str = REQUIREMENTS_UNAVAILABLE
    # The slot IDs the file itself declares (empty when it could not be read).
    file_slot_ids: frozenset[int] = frozenset()


class UnknownSlotsError(ValueError):
    """A preview named slot IDs the file, or the selected plate, does not have."""

    def __init__(self, slot_ids: list[int], plate_id: int | None = None):
        self.slot_ids = slot_ids
        where = f"on plate {plate_id}" if plate_id is not None else "in the file"
        super().__init__(f"Slot IDs not {where}: " + ", ".join(str(i) for i in slot_ids))


def no_slots_reason(slots: list[JobSlot]) -> str:
    """The hold text for a job with no slots."""
    return getattr(slots, "empty_reason", REQUIREMENTS_UNAVAILABLE)


def parse_filament_overrides(raw: str | None) -> list[dict]:
    """Parse persisted per-slot settings, resolving every flag.

    ``force_color_match`` and ``force_series_match`` are each the slot's own boolean, and ``True``
    when missing or not a literal boolean. ``pinned_tray_id`` is a non-negative integer (a global
    tray ID) or ``None``.
    """
    if not raw:
        return []
    try:
        overrides = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(overrides, list):
        return []
    normalized = []
    for override in overrides:
        if not isinstance(override, dict) or type(override.get("slot_id")) is not int:
            continue
        flags = {
            key: override[key] if type(override.get(key)) is bool else True
            for key in ("force_color_match", "force_series_match")
        }
        pin = override.get("pinned_tray_id")
        flags["pinned_tray_id"] = pin if type(pin) is int and pin >= 0 else None
        normalized.append({**override, **flags})
    return normalized


async def job_slots(
    db: AsyncSession,
    *,
    archive_id: int | None,
    library_file_id: int | None,
    plate_id: int | None,
    filament_overrides: str | None,
    archive: PrintArchive | None = None,
    library_file: LibraryFile | None = None,
) -> list[JobSlot]:
    """The job's slots: the 3MF's own filaments, with the per-slot settings applied.

    An override replaces a slot's type and colour, and its series ID when it carries one; ``""`` is a
    chosen filament with no series. Without one the slot keeps the 3MF's series. The nozzle always comes from the 3MF. Without a
    readable 3MF the persisted overrides alone describe the slots, and a job with neither has no
    slots; callers hold such a job with ``REQUIREMENTS_UNAVAILABLE``.
    """
    requirements = await job_requirements(
        db,
        archive_id=archive_id,
        library_file_id=library_file_id,
        plate_id=plate_id,
        archive=archive,
        library_file=library_file,
    )
    overrides = {o["slot_id"]: o for o in parse_filament_overrides(filament_overrides)}
    by_slot = {r["slot_id"]: r for r in requirements or []}
    slots = JobSlots()
    slots.file_slot_ids = frozenset(by_slot)
    if requirements == []:
        slots.empty_reason = NO_FILAMENT_INFO
    for slot_id in sorted(set(by_slot) | set(overrides)):
        req = by_slot.get(slot_id, {})
        override = overrides.get(slot_id, {})
        slots.append(
            JobSlot(
                slot_id=slot_id,
                type=override.get("type") or req.get("type") or "",
                tray_info_idx=(
                    req.get("tray_info_idx") if override.get("tray_info_idx") is None else override["tray_info_idx"]
                )
                or "",
                color=override.get("color") or req.get("color") or "",
                # Only dual-nozzle 3MFs carry a nozzle, so single-nozzle jobs skip the nozzle check.
                nozzle_id=req.get("nozzle_id"),
                match_series=override.get("force_series_match", True),
                match_colour=override.get("force_color_match", True),
                pinned_tray_id=override.get("pinned_tray_id"),
            )
        )
    return slots


def _pins(slots: list[JobSlot]) -> dict[int, int]:
    return {s.slot_id: s.pinned_tray_id for s in slots if s.pinned_tray_id is not None}


def _unmatched(matches: list[SlotMatch], fts: bool) -> list[tuple[JobSlot, bool]]:
    return [(m.slot, m.slot.nozzle_id is not None and not fts) for m in matches if m.tray is None]


def unmatched_slots(printer_id: int, slots: list[JobSlot] | None) -> list[tuple[JobSlot, bool]]:
    """Slots with no tray on the printer, each with whether to name its nozzle side.

    The eligibility test for choosing a printer: no tie-break, since it does not change whether
    every slot can be given a tray. Pins count, so a pin the printer cannot honour is unmatched.
    """
    if not slots:
        return []
    status = printer_manager.get_status(printer_id)
    fts = fts_installed(status) if status else False
    trays = build_loaded_trays(status) if status else []
    matches = match_slots(slots, trays, pins=_pins(slots), fts_installed=fts)
    return _unmatched(matches, fts)


def fit_reason(entries: list[tuple[JobSlot, bool]]) -> str:
    """The hold text for slots that have no tray, naming the level each failed on.

    ``Series not available: {label}, ...`` for slots that match on series and
    ``Material not available: {label}, ...`` for slots that match on material only, joined by
    ``"; "`` when a job has both. A slot's label is its series name (or just its material when it
    does not match on series) and its colour when that check is on, plus the nozzle side on
    dual-nozzle jobs (extruder 1 is the left nozzle, 0 the right). It does not say whether the
    colour or the series itself was the miss.
    """
    entries = sorted(entries, key=lambda e: e[0].slot_id)
    colour = [s.color if s.match_colour else None for s, _ in entries]
    by_prefix: dict[str, list[str]] = {SERIES_UNAVAILABLE_PREFIX: [], MATERIAL_UNAVAILABLE_PREFIX: []}
    for (slot, show_nozzle), color in zip(entries, colour, strict=True):
        prefix = SERIES_UNAVAILABLE_PREFIX if slot.match_series else MATERIAL_UNAVAILABLE_PREFIX
        idx = slot.tray_info_idx if slot.match_series else None
        label = resolve_label(slot.type, idx, color) or f"Slot {slot.slot_id}"
        if show_nozzle:
            label += " (Left Nozzle)" if slot.nozzle_id == 1 else " (Right Nozzle)"
        if label not in by_prefix[prefix]:
            by_prefix[prefix].append(label)
    return "; ".join(f"{prefix} {', '.join(labels)}" for prefix, labels in by_prefix.items() if labels)


async def check_fit(
    db: AsyncSession, printer_id: int, slots: list[JobSlot], sliced_nozzle: float | None = None
) -> str | None:
    """Can the printer take the job? A hold reason when not, ``None`` when it can.

    Compatibility only: nothing is assigned or stored, dispatch picks the trays. Checks run in
    order and the first failure is the reason: the nozzle (``sliced_nozzle`` is a property of the
    job, not of a slot), then the material. A job with no slots (its requirements cannot be read)
    is held, never passed unverified. Without printer status there is nothing to judge, so the
    job is not held.
    """
    status = printer_manager.get_status(printer_id)
    if nozzle_reason := nozzle_hold_reason(sliced_nozzle, status):
        return nozzle_reason
    if not slots:
        return no_slots_reason(slots)
    # Not held here (the queue pass must not flag a printer that is briefly silent); only dispatch,
    # which cannot assign trays without a status, holds with PRINTER_STATUS_UNAVAILABLE.
    if not status:
        return None
    unmatched = unmatched_slots(printer_id, slots)
    return fit_reason(unmatched) if unmatched else None


async def _match_on(
    db: AsyncSession, printer_id: int, slots: list[JobSlot], status, trays: list[dict]
) -> list[SlotMatch]:
    return match_slots(
        slots,
        trays,
        pins=_pins(slots),
        fts_installed=fts_installed(status),
        prefer_key=await prefer_lowest_key(db, printer_id, status, trays),
    )


async def match_job(db: AsyncSession, printer_id: int, slots: list[JobSlot]) -> list[SlotMatch] | None:
    """Choose a tray for every slot from the printer's live trays: the one assignment function.

    Dispatch and the print dialog preview both call this. ``None`` when the printer's status is
    unavailable.
    """
    status = printer_manager.get_status(printer_id)
    if not status:
        logger.warning("Cannot match filaments: printer %s status unavailable", printer_id)
        return None
    return await _match_on(db, printer_id, slots, status, build_loaded_trays(status))


async def assign_trays(
    db: AsyncSession, printer_id: int, slots: list[JobSlot], sliced_nozzle: float | None = None
) -> tuple[list[int] | None, str | None]:
    """Dispatch's tray assignment: ``(ams_mapping, None)``, or ``(None, hold reason)`` when the job does not fit.

    The nozzle is re-checked first, as the queue did. A job with no slots is held
    (``no_slots_reason``) and a missing printer status is held with ``PRINTER_STATUS_UNAVAILABLE``:
    dispatch never prints a job it could not verify.
    """
    if nozzle_reason := nozzle_hold_reason(sliced_nozzle, printer_manager.get_status(printer_id)):
        return None, nozzle_reason
    if not slots:
        return None, no_slots_reason(slots)
    matches = await match_job(db, printer_id, slots)
    if matches is None:
        return None, PRINTER_STATUS_UNAVAILABLE
    unmatched = _unmatched(matches, fts_installed(printer_manager.get_status(printer_id)))
    if unmatched:
        return None, fit_reason(unmatched)
    return build_ams_mapping(matches), None


class MatchPreview(list):
    """The matches for the print dialog (a list of ``SlotMatch``), plus the trays each slot may be pinned to."""

    eligible: dict[int, list[Tray]]


async def preview_match(
    db: AsyncSession,
    printer_id: int,
    *,
    archive_id: int | None,
    library_file_id: int | None,
    plate_id: int | None,
    slot_settings: list[dict],
) -> MatchPreview | None:
    """What dispatch would pick for a file on a printer, for the print dialog.

    ``slot_settings`` are per-slot ``force_color_match`` / ``force_series_match`` / ``pinned_tray_id``
    dicts, the same shape the queue stores; a slot without an entry has both checks on. ``eligible``
    maps each slot to the trays a manual pin may offer, from the matcher's own pin rule
    (``filament_matcher.eligible_trays``), so the dialog's tray picker lists what dispatch would honour.

    Raises ``UnknownSlotsError`` when the file can be read and ``slot_settings`` names a slot the file (or the
    selected plate) does not have (a settings entry would otherwise add a phantom slot that never matches).
    Queue create and update rebuild their settings from the file, so only this preview takes client slot IDs
    as given.
    """
    slots = await job_slots(
        db,
        archive_id=archive_id,
        library_file_id=library_file_id,
        plate_id=plate_id,
        filament_overrides=json.dumps(slot_settings),
    )
    if slots.file_slot_ids:
        unknown = sorted({s["slot_id"] for s in slot_settings} - slots.file_slot_ids)
        if unknown:
            raise UnknownSlotsError(unknown, plate_id)
    # One status snapshot feeds both the match and the eligible lists, so they always agree.
    status = printer_manager.get_status(printer_id)
    if not status:
        logger.warning("Cannot match filaments: printer %s status unavailable", printer_id)
        return None
    trays = build_loaded_trays(status)
    preview = MatchPreview(await _match_on(db, printer_id, slots, status, trays))
    preview.eligible = {slot.slot_id: eligible_trays(slot, trays) for slot in slots}
    return preview
