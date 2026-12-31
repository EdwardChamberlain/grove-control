"""Match the filament slots of a sliced job to the trays loaded in a printer.

One pure function, ``match_slots``, decides which tray feeds each job slot. The
scheduler uses it for eligibility, hold messages and the final AMS mapping, and
the preview endpoint uses it for the print dialog, so there is one answer.

Every check is a plain yes or no. Nothing is ranked by closeness, and there is no
similar-colour fallback. Each slot is compared on one of two levels, then on colour:

- Series (``match_series`` on): the series ID, ``tray_info_idx``, is equal and neither
  side is empty. The ID names the product, so the material is implied and not compared.
- Material (``match_series`` off): the material family is equal. PA-CF, PA12-CF and
  PAHT-CF are one family.
- Nozzle position: the tray must feed the extruder the slot is sliced for
  (dual-nozzle only; skipped when a filament switcher is installed).
- Colour (``match_colour``): the six RGB hex digits are equal. Alpha ``00`` (clear)
  is its own value: a clear tray never equals a job colour, which has no alpha.

A manual pin is an override. The pinned tray only has to be in the same material family
and not used by another slot; the series, nozzle and colour checks are skipped.

Among the trays that pass, the one with the lowest ``prefer_key`` wins (the
"prefer lowest remaining" ordering, when the caller enables it), then the lowest
global tray ID. All slots are solved together, so a tray is never used twice and
a slot is only left without a tray when no assignment gives every slot one.

The series ID is how a slot is declared, not a reading of what is physically loaded:
two spools entered as the same preset are interchangeable.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from backend.app.services.filament_label import normalize_hex
from backend.app.utils.filament_types import canonical_filament_type

# A loaded tray as built by the matching service's ``build_loaded_trays``. The keys read
# here are ``global_tray_id``, ``type``, ``tray_info_idx``, ``color`` (``#RRGGBB`` or
# ``#RRGGBBAA``) and ``extruder_id``; the ``prefer_key`` callback may read others.
Tray = Mapping[str, Any]

NO_MATCH = "no_match"
PIN_UNUSABLE = "pin_unusable"


@dataclass(frozen=True)
class JobSlot:
    """One filament slot of the sliced job and the checks that apply to it."""

    slot_id: int
    type: str
    tray_info_idx: str = ""
    color: str = ""
    nozzle_id: int | None = None
    match_series: bool = True
    match_colour: bool = True
    pinned_tray_id: int | None = None  # a tray picked by hand: only the material family is checked


@dataclass(frozen=True)
class SlotMatch:
    """The tray chosen for a slot, or the reason it has none."""

    slot: JobSlot
    tray: Tray | None
    reason: str | None = None


def _same_family(slot: JobSlot, tray: Tray) -> bool:
    return canonical_filament_type(slot.type or "") == canonical_filament_type(tray.get("type") or "")


def _series_matches(slot: JobSlot, tray: Tray) -> bool:
    wanted = (slot.tray_info_idx or "").strip()
    return bool(wanted) and wanted == (tray.get("tray_info_idx") or "").strip()


def _colour_matches(slot: JobSlot, tray: Tray) -> bool:
    slot_rgb, slot_alpha = normalize_hex(slot.color)
    tray_rgb, tray_alpha = normalize_hex(tray.get("color"))
    if not slot_rgb or slot_rgb != tray_rgb:
        return False
    return (slot_alpha == "00") == (tray_alpha == "00")


def _nozzle_matches(slot: JobSlot, tray: Tray, fts_installed: bool) -> bool:
    # nozzle_id is only set by the 3MF parser for dual-nozzle files, so single-nozzle jobs skip this.
    return slot.nozzle_id is None or fts_installed or tray.get("extruder_id") == slot.nozzle_id


def _passes(slot: JobSlot, tray: Tray, fts_installed: bool) -> bool:
    # The series ID implies the material, so the family is only compared when the series is not.
    if not (_series_matches(slot, tray) if slot.match_series else _same_family(slot, tray)):
        return False
    if not _nozzle_matches(slot, tray, fts_installed):
        return False
    return not slot.match_colour or _colour_matches(slot, tray)


def pin_eligible(slot: JobSlot, tray: Tray) -> bool:
    """The rule for a manual pin: the tray is the slot's material family (PA-CF, PA12-CF and PAHT-CF are one)."""
    return _same_family(slot, tray)


def eligible_trays(slot: JobSlot, trays: Sequence[Tray]) -> list[Tray]:
    """The trays a user may pin to a slot: what the print dialog's tray picker offers.

    Exactly the trays ``match_slots`` honours a pin to (``pin_eligible``): the slot's material family.
    Series, colour and nozzle are not checked, since a pin is an override. A tray another slot has
    pinned stays listed, since which slots take which trays is decided across all slots together.
    """
    return [t for t in trays if pin_eligible(slot, t)]


def eligible_trays_on_nozzle(slot: JobSlot, trays: Sequence[Tray], *, fts_installed: bool = False) -> list[Tray]:
    """``eligible_trays`` narrowed by the nozzle check the matcher applies to every unpinned slot.

    For choosing a filament with no printer yet (model-based assignment), where a dual-nozzle slot
    can only be fed from its own nozzle.
    """
    return [t for t in eligible_trays(slot, trays) if _nozzle_matches(slot, t, fts_installed)]


def match_slots(
    slots: Sequence[JobSlot],
    trays: Sequence[Tray],
    *,
    pins: Mapping[int, int] | None = None,
    fts_installed: bool = False,
    prefer_key: Callable[[Tray], Any] | None = None,
) -> list[SlotMatch]:
    """Choose a tray for every slot, never using a tray twice.

    ``pins`` maps ``slot_id`` to the global tray ID the user picked by hand.
    ``prefer_key`` orders the passing trays (lowest first) before the tray ID does.
    Returns one ``SlotMatch`` per slot, in the order of ``slots``.
    """
    if len({s.slot_id for s in slots}) != len(slots):
        raise ValueError("slot_id values must be unique")
    pins = pins or {}
    by_id = {t["global_tray_id"]: t for t in trays}
    ordered = sorted(trays, key=lambda t: (prefer_key(t) if prefer_key else 0, t["global_tray_id"]))

    # Pinned slots take their tray first; nothing else may use it.
    results: dict[int, SlotMatch] = {}
    pinned_ids: set[int] = set()
    for slot in slots:
        if slot.slot_id not in pins:
            continue
        tray = by_id.get(pins[slot.slot_id])
        if tray is not None and tray["global_tray_id"] not in pinned_ids and pin_eligible(slot, tray):
            pinned_ids.add(tray["global_tray_id"])
            results[slot.slot_id] = SlotMatch(slot, tray)
        else:
            results[slot.slot_id] = SlotMatch(slot, None, PIN_UNUSABLE)

    # The rest are matched together (augmenting paths), so one slot taking a tray
    # that another slot needs only happens when the other can use a different one.
    free = [s for s in slots if s.slot_id not in results]
    candidates = {
        s.slot_id: [t for t in ordered if t["global_tray_id"] not in pinned_ids and _passes(s, t, fts_installed)]
        for s in free
    }
    owner: dict[int, JobSlot] = {}  # global tray ID -> slot holding it

    def assign(slot: JobSlot, seen: set[int]) -> bool:
        tray_ids = [t["global_tray_id"] for t in candidates[slot.slot_id]]
        # Prefer the slot's best tray that nobody holds; only when all are held does a
        # holder move to another tray to make room.
        for tray_id in tray_ids:
            if tray_id not in owner:
                owner[tray_id] = slot
                return True
        for tray_id in tray_ids:
            if tray_id not in seen:
                seen.add(tray_id)
                if assign(owner[tray_id], seen):
                    owner[tray_id] = slot
                    return True
        return False

    for slot in free:
        assign(slot, set())

    chosen = {slot.slot_id: tray_id for tray_id, slot in owner.items()}
    for slot in free:
        tray_id = chosen.get(slot.slot_id)
        results[slot.slot_id] = (
            SlotMatch(slot, by_id[tray_id]) if tray_id is not None else SlotMatch(slot, None, NO_MATCH)
        )
    return [results[s.slot_id] for s in slots]


def build_ams_mapping(matches: Sequence[SlotMatch]) -> list[int] | None:
    """AMS mapping for a dispatch: position ``slot_id - 1``, value the global tray ID or -1.

    ``None`` when there are no slots to map.
    """
    slot_ids = [m.slot.slot_id for m in matches if m.slot.slot_id > 0]
    if not slot_ids:
        return None
    mapping = [-1] * max(slot_ids)
    for m in matches:
        if m.tray is not None and m.slot.slot_id > 0:
            mapping[m.slot.slot_id - 1] = m.tray["global_tray_id"]
    return mapping
