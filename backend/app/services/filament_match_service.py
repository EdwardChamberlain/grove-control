"""Filament matching for the queue: slots, loaded trays, fit and tray assignment.

This is the one place that turns a sliced job and a printer's live status into an answer.
``filament_matcher`` stays the pure yes/no matcher; this module feeds it:

- ``job_slots``: the job's slots from its 3MF plus the per-slot settings in ``filament_overrides``
  (both checks, and an optional ``pinned_tray_id``). A missing flag means the check is on.
- ``build_loaded_trays``: the trays loaded on a printer, keeping the alpha byte, the nozzle ID
  (Ext-L is the left nozzle, Ext-R the right) and the filament preset ID.
- ``check_fit``: the queue's question, "can this printer give every slot a tray?", answered with a
  ``Material not available: ...`` hold text or ``None``. It never assigns anything.
- ``assign_trays``: dispatch's question, "which tray feeds each slot?", from the live trays.
- ``preview_match``: the print dialog's answer, through the same code as dispatch.

A pin is always honoured when present: it must exist, be the slot's material family and not be used
by another slot, otherwise the slot has no tray and the job is held with the normal hold text.
A job whose slots cannot be determined (no readable 3MF and no stored per-slot settings) is held
with ``REQUIREMENTS_UNAVAILABLE`` rather than dispatched unverified.
"""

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
from backend.app.services.filament_label import load_label_lookups, resolve_label
from backend.app.services.filament_matcher import JobSlot, SlotMatch, build_ams_mapping, match_slots
from backend.app.services.printer_manager import printer_manager
from backend.app.services.queue_waiting import PRINTER_STATUS_UNAVAILABLE_MESSAGE

logger = logging.getLogger(__name__)

# Hold text for a job whose slots have no tray on the printer; see ``fit_reason``.
MATERIAL_UNAVAILABLE_PREFIX = "Material not available:"
# Hold text for a job whose slots cannot be determined at all: the 3MF cannot be read and there
# are no stored per-slot settings. Such a job is never dispatched unverified.
REQUIREMENTS_UNAVAILABLE = "Filament requirements unavailable"
# The same hold when the file is readable but declares no filament at all.
NO_FILAMENT_INFO = f"{REQUIREMENTS_UNAVAILABLE}: no filament information in file"
# Dispatch could not read the printer's status. Cleared by the next fit check.
PRINTER_STATUS_UNAVAILABLE = PRINTER_STATUS_UNAVAILABLE_MESSAGE
# Every waiting reason this module writes. The queue clears only these on a successful fit, so
# drying, nozzle, busy and other holds are left to the gates that own them.
_FIT_REASON_PREFIXES = (MATERIAL_UNAVAILABLE_PREFIX, REQUIREMENTS_UNAVAILABLE, PRINTER_STATUS_UNAVAILABLE)


def is_fit_reason(reason: str | None) -> bool:
    """Whether a waiting reason is a job-fit hold, the only kind the fit check may clear."""
    return bool(reason) and reason.startswith(_FIT_REASON_PREFIXES)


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
) -> list[dict] | None:
    """Resolve the 3MF behind a queue item or candidate and parse the per-slot
    filament requirements out of it. ``None`` when there is no file to read, ``[]`` when the file
    declares no filament. Thin DB-resolver wrapper around
    ``filament_requirements.extract_filament_requirements`` so the VP
    queue-mode write path (#1188) can reuse the same parser at upload
    time.
    """
    from backend.app.services.filament_requirements import extract_filament_requirements

    file_path: Path | None = None
    if archive_id:
        result = await db.execute(select(PrintArchive).where(PrintArchive.id == archive_id))
        archive = result.scalar_one_or_none()
        if archive:
            file_path = settings.base_dir / archive.file_path
    elif library_file_id:
        result = await db.execute(LibraryFile.active().where(LibraryFile.id == library_file_id))
        library_file = result.scalar_one_or_none()
        if library_file:
            lib_path = Path(library_file.file_path)
            file_path = lib_path if lib_path.is_absolute() else settings.base_dir / library_file.file_path

    if not file_path or not file_path.exists():
        return None

    filaments = extract_filament_requirements(file_path, plate_id=plate_id)
    return filaments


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


def no_slots_reason(slots: list[JobSlot]) -> str:
    """The hold text for a job with no slots."""
    return getattr(slots, "empty_reason", REQUIREMENTS_UNAVAILABLE)


def parse_filament_overrides(raw: str | None) -> list[dict]:
    """Parse persisted per-slot settings, resolving every flag.

    ``force_color_match`` and ``force_finish_match`` are each the slot's own boolean, and ``True``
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
            for key in ("force_color_match", "force_finish_match")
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
) -> list[JobSlot]:
    """The job's slots: the 3MF's own filaments, with the per-slot settings applied.

    An override replaces a slot's type and colour. The finish and nozzle always come from the
    3MF. Without a readable 3MF the persisted overrides alone describe the slots, and a job with
    neither has no slots; callers hold such a job with ``REQUIREMENTS_UNAVAILABLE``.
    """
    requirements = await job_requirements(db, archive_id=archive_id, library_file_id=library_file_id, plate_id=plate_id)
    overrides = {o["slot_id"]: o for o in parse_filament_overrides(filament_overrides)}
    by_slot = {r["slot_id"]: r for r in requirements or []}
    slots = JobSlots()
    if requirements == []:
        slots.empty_reason = NO_FILAMENT_INFO
    for slot_id in sorted(set(by_slot) | set(overrides)):
        req = by_slot.get(slot_id, {})
        override = overrides.get(slot_id, {})
        slots.append(
            JobSlot(
                slot_id=slot_id,
                type=override.get("type") or req.get("type") or "",
                tray_info_idx=req.get("tray_info_idx") or "",
                color=override.get("color") or req.get("color") or "",
                # Only dual-nozzle 3MFs carry a nozzle, so single-nozzle jobs skip the nozzle check.
                nozzle_id=req.get("nozzle_id"),
                match_finish=override.get("force_finish_match", True),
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


async def fit_reason(db: AsyncSession, entries: list[tuple[JobSlot, bool]]) -> str:
    """``Material not available: {label}, ...`` for slots that have no tray.

    The label leaves out the finish and the colour when that check is off for the slot, and
    the nozzle side (extruder 1 is the left nozzle, 0 the right) is added on dual-nozzle jobs.
    It does not say which check failed.
    """
    entries = sorted(entries, key=lambda e: e[0].slot_id)
    finish = [s.tray_info_idx if s.match_finish else None for s, _ in entries]
    colour = [s.color if s.match_colour else None for s, _ in entries]
    lookups = await load_label_lookups(db, colour)
    labels: list[str] = []
    for (slot, show_nozzle), idx, color in zip(entries, finish, colour, strict=True):
        label = resolve_label(slot.type, idx, color, lookups) or f"Slot {slot.slot_id}"
        if show_nozzle:
            label += " (Left Nozzle)" if slot.nozzle_id == 1 else " (Right Nozzle)"
        if label not in labels:
            labels.append(label)
    return f"{MATERIAL_UNAVAILABLE_PREFIX} {', '.join(labels)}"


async def check_fit(db: AsyncSession, printer_id: int, slots: list[JobSlot]) -> str | None:
    """Can the printer give every slot a tray? A hold reason when not, ``None`` when it can.

    Compatibility only: nothing is assigned or stored, dispatch picks the trays. Checks run in
    order and the first failure is the reason; a nozzle check slots in before the material check.
    A job with no slots (its requirements cannot be read) is held, never passed unverified.
    Without printer status there is nothing to judge, so the job is not held.
    """
    if not slots:
        return no_slots_reason(slots)
    # Not held here (the queue pass must not flag a printer that is briefly silent); only dispatch,
    # which cannot assign trays without a status, holds with PRINTER_STATUS_UNAVAILABLE.
    if not printer_manager.get_status(printer_id):
        return None
    unmatched = unmatched_slots(printer_id, slots)
    return await fit_reason(db, unmatched) if unmatched else None


async def match_job(db: AsyncSession, printer_id: int, slots: list[JobSlot]) -> list[SlotMatch] | None:
    """Choose a tray for every slot from the printer's live trays: the one assignment function.

    Dispatch and the print dialog preview both call this. ``None`` when the printer's status is
    unavailable.
    """
    status = printer_manager.get_status(printer_id)
    if not status:
        logger.warning("Cannot match filaments: printer %s status unavailable", printer_id)
        return None
    trays = build_loaded_trays(status)
    return match_slots(
        slots,
        trays,
        pins=_pins(slots),
        fts_installed=fts_installed(status),
        prefer_key=await prefer_lowest_key(db, printer_id, status, trays),
    )


async def assign_trays(db: AsyncSession, printer_id: int, slots: list[JobSlot]) -> tuple[list[int] | None, str | None]:
    """Dispatch's tray assignment: ``(ams_mapping, None)``, or ``(None, hold reason)`` when a slot has none.

    A job with no slots is held (``no_slots_reason``) and a missing printer status is held with
    ``PRINTER_STATUS_UNAVAILABLE``: dispatch never prints a job it could not verify.
    """
    if not slots:
        return None, no_slots_reason(slots)
    matches = await match_job(db, printer_id, slots)
    if matches is None:
        return None, PRINTER_STATUS_UNAVAILABLE
    unmatched = _unmatched(matches, fts_installed(printer_manager.get_status(printer_id)))
    if unmatched:
        return None, await fit_reason(db, unmatched)
    return build_ams_mapping(matches), None


async def preview_match(
    db: AsyncSession,
    printer_id: int,
    *,
    archive_id: int | None,
    library_file_id: int | None,
    plate_id: int | None,
    slot_settings: list[dict],
) -> list[SlotMatch] | None:
    """What dispatch would pick for a file on a printer, for the print dialog.

    ``slot_settings`` are per-slot ``force_color_match`` / ``force_finish_match`` / ``pinned_tray_id``
    dicts, the same shape the queue stores; a slot without an entry has both checks on.
    """
    slots = await job_slots(
        db,
        archive_id=archive_id,
        library_file_id=library_file_id,
        plate_id=plate_id,
        filament_overrides=json.dumps(slot_settings),
    )
    return await match_job(db, printer_id, slots)
