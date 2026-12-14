"""The filament match service: fit check, tray assignment, pins and the preview.

Dispatch, the queue's fit check and the print dialog preview all go through this module, so the
tests drive them with the same fake printer status and compare the answers.
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from backend.app.services import filament_match_service as svc
from backend.app.services.filament_match_service import (
    MATERIAL_UNAVAILABLE_PREFIX,
    NO_FILAMENT_INFO,
    NOZZLE_UNAVAILABLE_PREFIX,
    PRINTER_STATUS_UNAVAILABLE,
    REQUIREMENTS_UNAVAILABLE,
    assign_trays,
    check_fit,
    is_fit_reason,
    job_slots,
    match_job,
    preview_match,
)
from backend.app.services.filament_matcher import JobSlot

RED = "FF0000FF"
GREEN = "00FF00FF"


def _tray(tray_id, tray_type="PLA", color=RED, idx="GFA00"):
    return {"id": tray_id, "tray_type": tray_type, "tray_color": color, "tray_info_idx": idx}


def _status(*trays, vt=()):
    return SimpleNamespace(
        raw_data={"ams": [{"id": 0, "tray": list(trays)}], "vt_tray": list(vt)},
        ams_filament_backup=None,
        fila_switch=None,
    )


@pytest.fixture
def printer():
    """A printer whose status the test sets with ``printer.status = ...``."""
    holder = SimpleNamespace(status=None)
    with (
        patch.object(svc.printer_manager, "get_status", side_effect=lambda _pid: holder.status),
        patch.object(svc, "_prefer_lowest_enabled", return_value=False),
    ):
        yield holder


def _slot(slot_id=1, *, finish=False, colour=True, color="#FF0000", pin=None, type="PLA", idx=""):
    return JobSlot(
        slot_id=slot_id,
        type=type,
        tray_info_idx=idx,
        color=color,
        match_finish=finish,
        match_colour=colour,
        pinned_tray_id=pin,
    )


class TestIsFitReason:
    def test_only_the_job_fit_holds_are_fit_reasons(self):
        assert is_fit_reason(f"{MATERIAL_UNAVAILABLE_PREFIX} PLA")
        assert is_fit_reason(f"{NOZZLE_UNAVAILABLE_PREFIX} 0.6 mm")
        assert is_fit_reason(REQUIREMENTS_UNAVAILABLE)
        for other in (None, "", "Waiting for AMS drying to complete", "Busy: P1"):
            assert not is_fit_reason(other)


class TestCheckFit:
    async def test_fits_when_every_slot_has_a_tray(self, printer, db_session):
        printer.status = _status(_tray(0, color=RED))

        assert await check_fit(db_session, 1, [_slot()]) is None

    async def test_names_the_missing_material(self, printer, db_session):
        printer.status = _status(_tray(0, color=GREEN))

        assert await check_fit(db_session, 1, [_slot()]) == "Material not available: PLA #FF0000"

    async def test_unavailable_status_is_not_a_hold(self, printer, db_session):
        printer.status = None

        assert await check_fit(db_session, 1, [_slot()]) is None

    async def test_a_job_with_no_slots_is_held_whatever_the_printer_has(self, printer, db_session):
        printer.status = _status(_tray(0))
        assert await check_fit(db_session, 1, []) == REQUIREMENTS_UNAVAILABLE
        printer.status = None
        assert await check_fit(db_session, 1, []) == REQUIREMENTS_UNAVAILABLE

    async def test_a_pin_the_printer_cannot_honour_is_a_hold(self, printer, db_session):
        printer.status = _status(_tray(0, color=RED))

        assert await check_fit(db_session, 1, [_slot(pin=9)]) == "Material not available: PLA #FF0000"


class TestAssignTrays:
    async def test_assigns_from_the_live_trays(self, printer, db_session):
        printer.status = _status(_tray(0, color=GREEN), _tray(1, color=RED))

        assert await assign_trays(db_session, 1, [_slot()]) == ([1], None)

    async def test_prefer_lowest_orders_the_candidates(self, printer, db_session):
        printer.status = _status(
            {**_tray(0), "remain": 80},
            {**_tray(1), "remain": 10},
        )
        with patch.object(svc, "_prefer_lowest_enabled", return_value=True):
            assert await assign_trays(db_session, 1, [_slot()]) == ([1], None)
        assert await assign_trays(db_session, 1, [_slot()]) == ([0], None)

    async def test_a_pin_is_honoured_even_with_both_checks_on(self, printer, db_session):
        printer.status = _status(_tray(0, color=RED), _tray(1, color=GREEN))

        # The slot wants red, the pin says the green tray: the pin wins.
        assert await assign_trays(db_session, 1, [_slot(finish=True, colour=True, pin=1, idx="GFA00")]) == ([1], None)

    async def test_a_pin_of_another_material_is_unmatched_not_rematched(self, printer, db_session):
        printer.status = _status(_tray(0, color=RED), _tray(1, "PETG", color=RED))

        mapping, reason = await assign_trays(db_session, 1, [_slot(pin=1)])

        assert mapping is None
        assert reason == "Material not available: PLA #FF0000"

    async def test_a_vanished_pin_is_unmatched_not_rematched(self, printer, db_session):
        printer.status = _status(_tray(0, color=RED))

        assert await assign_trays(db_session, 1, [_slot(pin=5)]) == (None, "Material not available: PLA #FF0000")

    async def test_a_pinned_tray_is_not_given_to_another_slot(self, printer, db_session):
        printer.status = _status(_tray(0, color=RED))

        # Slot 2 pins the only red tray, so slot 1 (also red) has none.
        mapping, reason = await assign_trays(db_session, 1, [_slot(1), _slot(2, pin=0)])

        assert mapping is None
        assert reason == "Material not available: PLA #FF0000"

    async def test_a_job_with_no_slots_is_not_dispatched_unverified(self, printer, db_session):
        printer.status = _status(_tray(0))
        assert await assign_trays(db_session, 1, []) == (None, REQUIREMENTS_UNAVAILABLE)

    async def test_no_status_means_nothing_to_map(self, printer, db_session):
        printer.status = None
        assert await assign_trays(db_session, 1, [_slot()]) == (None, PRINTER_STATUS_UNAVAILABLE)


class TestPreviewParity:
    """The preview and dispatch are one code path: same slots in, same trays out."""

    @pytest.mark.parametrize(
        "settings",
        [
            [],
            [{"slot_id": 1, "force_color_match": False, "force_finish_match": False}],
            [{"slot_id": 1, "pinned_tray_id": 1}],
            [{"slot_id": 1, "pinned_tray_id": 1, "force_color_match": False, "force_finish_match": False}],
            [{"slot_id": 1, "pinned_tray_id": 2}],
            [{"slot_id": 1, "pinned_tray_id": 9}],
        ],
    )
    async def test_preview_and_dispatch_choose_the_same_trays(self, printer, db_session, settings):
        import json

        printer.status = _status(
            _tray(0, color=GREEN, idx="GFA01"), _tray(1, color=RED, idx="GFA00"), _tray(2, "PETG", color=RED)
        )
        requirements = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "tray_info_idx": "GFA00"}]
        with patch.object(svc, "job_requirements", return_value=requirements):
            preview = await preview_match(
                db_session, 1, archive_id=1, library_file_id=None, plate_id=None, slot_settings=settings
            )
            slots = await job_slots(
                db_session,
                archive_id=1,
                library_file_id=None,
                plate_id=None,
                filament_overrides=json.dumps(settings),
            )
            dispatched = await match_job(db_session, 1, slots)

        assert [m.tray and m.tray["global_tray_id"] for m in preview] == [
            m.tray and m.tray["global_tray_id"] for m in dispatched
        ]


class TestNoSlotsReasons:
    """A job without material information is never valid: the hold text says which kind."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("requirements", "expected"),
        [(None, REQUIREMENTS_UNAVAILABLE), ([], NO_FILAMENT_INFO)],
    )
    async def test_empty_slots_carry_their_reason(self, db_session, requirements, expected):
        async def _requirements(*_args, **_kwargs):
            return requirements

        with patch.object(svc, "job_requirements", _requirements):
            slots = await job_slots(
                db_session, archive_id=None, library_file_id=None, plate_id=None, filament_overrides=None
            )

        assert slots == []
        assert await check_fit(db_session, 1, slots) == expected
        assert await assign_trays(db_session, 1, slots) == (None, expected)

    def test_every_hold_text_is_a_fit_reason(self):
        assert is_fit_reason(NO_FILAMENT_INFO)
        assert is_fit_reason(REQUIREMENTS_UNAVAILABLE)
        assert is_fit_reason(PRINTER_STATUS_UNAVAILABLE)
