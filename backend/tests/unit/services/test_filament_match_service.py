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
    SERIES_UNAVAILABLE_PREFIX,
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


def _slot(slot_id=1, *, series=False, colour=True, color="#FF0000", pin=None, type="PLA", idx=""):
    return JobSlot(
        slot_id=slot_id,
        type=type,
        tray_info_idx=idx,
        color=color,
        match_series=series,
        match_colour=colour,
        pinned_tray_id=pin,
    )


class TestIsFitReason:
    def test_only_the_job_fit_holds_are_fit_reasons(self):
        assert is_fit_reason(f"{MATERIAL_UNAVAILABLE_PREFIX} PLA")
        assert is_fit_reason(f"{SERIES_UNAVAILABLE_PREFIX} Bambu PLA Matte")
        assert is_fit_reason("Series not available: Bambu PLA Matte #FF0000; Material not available: PETG")
        assert is_fit_reason(f"{NOZZLE_UNAVAILABLE_PREFIX} 0.6 mm")
        assert is_fit_reason(REQUIREMENTS_UNAVAILABLE)
        for other in (
            None,
            "",
            "Waiting for AMS drying to complete",
            "Busy: P1",
            "Series unavailable",
            "Waiting on PLA",
        ):
            assert not is_fit_reason(other)

    def test_the_prefixes_are_the_texts_the_service_writes(self):
        assert SERIES_UNAVAILABLE_PREFIX == "Series not available:"
        assert MATERIAL_UNAVAILABLE_PREFIX == "Material not available:"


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


class TestStoredSlotFlags:
    def test_a_missing_or_non_boolean_series_flag_means_on(self):
        from backend.app.services.filament_match_service import parse_filament_overrides

        raw = (
            '[{"slot_id": 1}, {"slot_id": 2, "force_series_match": false},'
            ' {"slot_id": 3, "force_series_match": "no"}, {"slot_id": 4, "force_color_match": false}]'
        )

        flags = {o["slot_id"]: (o["force_series_match"], o["force_color_match"]) for o in parse_filament_overrides(raw)}

        assert flags == {1: (True, True), 2: (False, True), 3: (True, True), 4: (True, False)}

    def test_the_pre_rename_key_is_not_read_and_defaults_to_on(self):
        from backend.app.services.filament_match_service import parse_filament_overrides

        (slot,) = parse_filament_overrides('[{"slot_id": 1, "force_finish_match": false}]')

        assert slot["force_series_match"] is True

    async def test_job_slots_carry_the_flag_to_the_matcher(self, db_session):
        requirements = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "tray_info_idx": "GFA01"}]
        with patch.object(svc, "job_requirements", return_value=requirements):
            slots = await job_slots(
                db_session,
                archive_id=1,
                library_file_id=None,
                plate_id=None,
                filament_overrides='[{"slot_id": 1, "force_series_match": false}]',
            )

        assert [(s.match_series, s.match_colour, s.tray_info_idx) for s in slots] == [(False, True, "GFA01")]

    async def test_a_catalogue_override_replaces_the_sliced_series(self, db_session):
        requirements = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "tray_info_idx": "GFA00"}]
        with patch.object(svc, "job_requirements", return_value=requirements):
            slots = await job_slots(
                db_session,
                archive_id=1,
                library_file_id=None,
                plate_id=None,
                filament_overrides='[{"slot_id": 1, "type": "PLA", "color": "#C12E1F", "tray_info_idx": "GFA01"}]',
            )

        assert [(s.tray_info_idx, s.color) for s in slots] == [("GFA01", "#C12E1F")]

    async def test_an_override_without_a_series_keeps_the_sliced_series(self, db_session):
        requirements = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "tray_info_idx": "GFA00"}]
        with patch.object(svc, "job_requirements", return_value=requirements):
            slots = await job_slots(
                db_session,
                archive_id=1,
                library_file_id=None,
                plate_id=None,
                filament_overrides='[{"slot_id": 1, "type": "PLA", "color": "#00FF00"}]',
            )

        assert [(s.tray_info_idx, s.color) for s in slots] == [("GFA00", "#00FF00")]

    async def test_a_chosen_filament_with_no_series_replaces_the_sliced_series(self, db_session):
        requirements = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "tray_info_idx": "GFA00"}]
        with patch.object(svc, "job_requirements", return_value=requirements):
            slots = await job_slots(
                db_session,
                archive_id=1,
                library_file_id=None,
                plate_id=None,
                filament_overrides='[{"slot_id": 1, "type": "PLA", "color": "#00FF00", "tray_info_idx": ""}]',
            )

        assert [(s.tray_info_idx, s.match_series) for s in slots] == [("", True)]


class TestHoldNamesTheFailingLevel:
    """Series slots read ``Series not available``, material-only slots ``Material not available``."""

    async def test_a_series_slot_names_the_series_and_colour(self, printer, db_session):
        printer.status = _status(_tray(0, color=RED, idx="GFA00"))
        slot = _slot(series=True, idx="GFA01")

        assert await check_fit(db_session, 1, [slot]) == "Series not available: Bambu PLA Matte #FF0000"
        assert await assign_trays(db_session, 1, [slot]) == (None, "Series not available: Bambu PLA Matte #FF0000")

    def test_a_catalogue_override_is_named_by_its_series_and_colour(self):
        slot = JobSlot(slot_id=1, type="PLA", tray_info_idx="GFA01", color="#C12E1F")

        reason = svc.fit_reason([(slot, False)])

        assert reason.startswith(SERIES_UNAVAILABLE_PREFIX)
        assert "Bambu PLA Matte" in reason

    async def test_a_series_slot_with_colour_off_names_only_the_series(self, printer, db_session):
        printer.status = _status(_tray(0, color=RED, idx="GFA00"))

        reason = await check_fit(db_session, 1, [_slot(series=True, colour=False, idx="GFL03")])

        assert reason == "Series not available: eSUN PLA+"

    async def test_the_series_is_named_even_when_the_colour_is_what_missed(self, printer, db_session):
        printer.status = _status(_tray(0, color=GREEN, idx="GFA01"))

        assert await check_fit(db_session, 1, [_slot(series=True, idx="GFA01")]) == (
            "Series not available: Bambu PLA Matte #FF0000"
        )

    async def test_a_material_slot_does_not_name_a_series(self, printer, db_session):
        printer.status = _status(_tray(0, color=RED, idx="GFA00"))
        slot = _slot(series=False, idx="GFA01", type="PETG")

        assert await check_fit(db_session, 1, [slot]) == "Material not available: PETG #FF0000"
        assert await check_fit(db_session, 1, [_slot(series=False, colour=False, type="PETG")]) == (
            "Material not available: PETG"
        )

    async def test_a_custom_series_shows_the_material_and_its_raw_id(self, printer, db_session):
        printer.status = _status(_tray(0, color=RED, idx="GFA00"))

        assert await check_fit(db_session, 1, [_slot(series=True, idx="P4d64437")]) == (
            "Series not available: PLA P4d64437 #FF0000"
        )

    async def test_a_series_slot_whose_file_has_no_id_is_held_by_series(self, printer, db_session):
        printer.status = _status(_tray(0, color=RED, idx="GFA00"))

        assert await check_fit(db_session, 1, [_slot(series=True, idx="")]) == "Series not available: PLA #FF0000"

    async def test_both_levels_in_one_job_read_as_two_clauses(self, printer, db_session):
        printer.status = _status(_tray(0, color=GREEN, idx="GFA00"))
        slots = [
            _slot(1, series=True, idx="GFA01"),
            _slot(2, series=False, type="PETG", color="#0000FF"),
            _slot(3, series=True, idx="GFL03", color="#00FF00"),
            _slot(4, series=False, type="TPU", color="#0000FF"),
        ]

        assert await check_fit(db_session, 1, slots) == (
            "Series not available: Bambu PLA Matte #FF0000, eSUN PLA+ #00FF00; "
            "Material not available: PETG #0000FF, TPU #0000FF"
        )

    async def test_identical_slots_are_listed_once(self, printer, db_session):
        printer.status = _status(_tray(0, color=GREEN, idx="GFA00"))
        slots = [_slot(1, series=True, idx="GFA01"), _slot(2, series=True, idx="GFA01")]

        assert await check_fit(db_session, 1, slots) == "Series not available: Bambu PLA Matte #FF0000"

    @pytest.mark.parametrize(("nozzle", "side"), [(1, "Left"), (0, "Right")])
    async def test_dual_nozzle_slots_keep_their_nozzle_suffix_at_both_levels(self, printer, db_session, nozzle, side):
        printer.status = _status(_tray(0, color=RED, idx="GFA00"))
        series = JobSlot(1, "PLA", "GFA01", "#FF0000", nozzle, True, True)
        material = JobSlot(2, "PETG", "", "#FF0000", nozzle, False, False)

        assert await check_fit(db_session, 1, [series, material]) == (
            f"Series not available: Bambu PLA Matte #FF0000 ({side} Nozzle); Material not available: PETG ({side} Nozzle)"
        )

    async def test_the_colour_is_named_from_the_catalogue(self, printer, db_session):
        from backend.app.models.color_catalog import ColorCatalogEntry

        db_session.add(
            ColorCatalogEntry(
                manufacturer="Bambu Lab", color_name="Ivory White", hex_color="#FFFFFF", material="PLA Matte"
            )
        )
        await db_session.commit()
        printer.status = _status(_tray(0, color=RED, idx="GFA00"))
        slot = _slot(series=True, idx="GFA01", color="#FFFFFF")

        assert await check_fit(db_session, 1, [slot]) == "Series not available: Bambu PLA Matte Ivory White"

    async def test_a_pin_that_cannot_be_honoured_follows_the_slots_level(self, printer, db_session):
        printer.status = _status(_tray(0, "PETG", color=RED, idx="GFA01"))

        assert await check_fit(db_session, 1, [_slot(series=True, idx="GFA01", pin=0)]) == (
            "Series not available: Bambu PLA Matte #FF0000"
        )
        assert await check_fit(db_session, 1, [_slot(series=False, idx="GFA01", pin=0)]) == (
            "Material not available: PLA #FF0000"
        )


class TestSeriesVersusMaterialFit:
    """One path decides the fit: the same trays pass or fail by the slot's level."""

    @pytest.mark.parametrize(
        ("series", "slot_type", "tray_type", "tray_idx", "fits"),
        [
            (True, "PLA", "PLA", "GFA01", True),
            (True, "PLA", "PLA", "GFA00", False),  # same material, another series
            (True, "PLA", "PLA", "GFL03", False),  # same material, another brand
            (True, "PLA", "PLA", "", False),  # tray without a series ID
            (False, "PLA", "PLA", "GFA00", True),
            (False, "PLA", "PLA", "GFL03", True),
            (False, "PLA", "PLA", "", True),
            (False, "PLA", "PETG", "GFA01", False),  # the ID is not compared when series is off
        ],
    )
    async def test_fit_and_assignment_agree(self, printer, db_session, series, slot_type, tray_type, tray_idx, fits):
        printer.status = _status(_tray(0, tray_type, color=RED, idx=tray_idx))
        slot = _slot(series=series, idx="GFA01", type=slot_type)

        fit = await check_fit(db_session, 1, [slot])
        mapping, reason = await assign_trays(db_session, 1, [slot])

        assert (fit is None) is fits
        assert (mapping == [0]) is fits
        assert reason == fit

    @pytest.mark.parametrize("colour", [True, False])
    @pytest.mark.parametrize("series", [True, False])
    async def test_series_and_colour_are_independent(self, printer, db_session, series, colour):
        printer.status = _status(_tray(0, color=GREEN, idx="GFA01"), _tray(1, color=RED, idx="GFA00"))
        slot = _slot(series=series, colour=colour, idx="GFA01")

        mapping, reason = await assign_trays(db_session, 1, [slot])

        # Tray 0: right series, wrong colour. Tray 1: right colour, wrong series. Both are PLA.
        expected = {(True, True): None, (True, False): [0], (False, True): [1], (False, False): [0]}[(series, colour)]
        assert mapping == expected
        assert (reason is None) is (expected is not None)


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
        assert await assign_trays(db_session, 1, [_slot(series=True, colour=True, pin=1, idx="GFA00")]) == ([1], None)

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
            [{"slot_id": 1, "force_color_match": False, "force_series_match": False}],
            [{"slot_id": 1, "pinned_tray_id": 1}],
            [{"slot_id": 1, "pinned_tray_id": 1, "force_color_match": False, "force_series_match": False}],
            [{"slot_id": 1, "pinned_tray_id": 2}],
            [{"slot_id": 1, "pinned_tray_id": 9}],
            [{"slot_id": 1, "force_series_match": True, "force_color_match": False}],
            [{"slot_id": 1, "force_series_match": False, "force_color_match": True}],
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


class TestPreviewSnapshot:
    @pytest.mark.asyncio
    async def test_matches_and_eligible_lists_come_from_one_status_snapshot(self, printer, db_session):
        first = _status(_tray(0, color=RED), _tray(1, color=GREEN))
        second = _status(_tray(0, "PETG", color=RED))
        snapshots = iter([first, second, second, second])
        printer.status = None
        requirements = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "tray_info_idx": "GFA00"}]
        with (
            patch.object(svc.printer_manager, "get_status", side_effect=lambda _pid: next(snapshots)) as get_status,
            patch.object(svc, "job_requirements", return_value=requirements),
        ):
            preview = await preview_match(
                db_session, 1, archive_id=1, library_file_id=None, plate_id=None, slot_settings=[]
            )

        # The status changed after the first read; the preview used only that first read.
        assert get_status.call_count == 1
        assert [m.tray["global_tray_id"] for m in preview] == [0]
        assert [t["global_tray_id"] for t in preview.eligible[1]] == [0, 1]

    @pytest.mark.asyncio
    async def test_no_status_means_no_preview(self, printer, db_session):
        printer.status = None
        requirements = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "tray_info_idx": "GFA00"}]
        with patch.object(svc, "job_requirements", return_value=requirements):
            assert (
                await preview_match(db_session, 1, archive_id=1, library_file_id=None, plate_id=None, slot_settings=[])
                is None
            )


class TestPreviewUnknownSlots:
    @pytest.mark.asyncio
    async def test_a_slot_the_file_lacks_is_rejected(self, printer, db_session):
        printer.status = _status(_tray(0, color=RED))
        requirements = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "tray_info_idx": "GFA00"}]
        with (
            patch.object(svc, "job_requirements", return_value=requirements),
            pytest.raises(svc.UnknownSlotsError) as raised,
        ):
            await preview_match(
                db_session,
                1,
                archive_id=1,
                library_file_id=None,
                plate_id=None,
                slot_settings=[{"slot_id": 1}, {"slot_id": 4}],
            )
        assert raised.value.slot_ids == [4]
        assert str(raised.value) == "Slot IDs not in the file: 4"

    @pytest.mark.asyncio
    async def test_the_message_names_the_plate_when_one_is_selected(self, printer, db_session):
        printer.status = _status(_tray(0, color=RED))
        requirements = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "tray_info_idx": "GFA00"}]
        with (
            patch.object(svc, "job_requirements", return_value=requirements),
            pytest.raises(svc.UnknownSlotsError) as raised,
        ):
            await preview_match(
                db_session,
                1,
                archive_id=1,
                library_file_id=None,
                plate_id=2,
                slot_settings=[{"slot_id": 3}],
            )
        assert str(raised.value) == "Slot IDs not on plate 2: 3"

    @pytest.mark.asyncio
    async def test_an_unreadable_file_cannot_be_checked_so_nothing_is_rejected(self, printer, db_session):
        printer.status = _status(_tray(0, color=RED))
        with patch.object(svc, "job_requirements", return_value=None):
            preview = await preview_match(
                db_session, 1, archive_id=1, library_file_id=None, plate_id=None, slot_settings=[{"slot_id": 4}]
            )
        assert [m.slot.slot_id for m in preview] == [4]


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


class TestNozzleTelemetryHelpers:
    """H2 hotend telemetry: which nozzles are mounted and how ids are indexed."""

    def test_missing_entry_is_treated_as_mounted(self):
        assert svc._nozzle_is_mounted(None) is True

    def test_only_na_serial_with_no_temperature_rating_is_parked(self):
        assert svc._nozzle_is_mounted({"serial_number": "N/A", "max_temp": 0}) is False
        assert svc._nozzle_is_mounted({"serial_number": " n/a ", "max_temp": "0"}) is False

    @pytest.mark.parametrize(
        "entry",
        [
            {"serial_number": "ABC123", "max_temp": 0},
            {"serial_number": "N/A", "max_temp": 300},
            {"serial_number": "N/A", "max_temp": "unknown"},
            {"serial_number": None, "max_temp": None},
        ],
    )
    def test_incomplete_or_rated_telemetry_stays_fail_safe(self, entry):
        assert svc._nozzle_is_mounted(entry) is True

    def test_nozzle_rack_is_indexed_by_integer_id_skipping_junk(self):
        status = SimpleNamespace(
            nozzle_rack=["junk", {"id": "x"}, {"id": None}, {"id": "1", "diameter": 0.4}, {"id": 0}]
        )
        assert svc._nozzle_info_by_id(status) == {1: {"id": "1", "diameter": 0.4}, 0: {"id": 0}}

    def test_status_without_a_rack_gives_an_empty_index(self):
        assert svc._nozzle_info_by_id(SimpleNamespace()) == {}
        assert svc._nozzle_info_by_id(SimpleNamespace(nozzle_rack=None)) == {}


class TestSpoolmanModeProbe:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(("value", "expected"), [("true", True), ("TRUE", True), ("false", False), (None, False)])
    async def test_reads_the_setting(self, value, expected):
        async def fake(db, key):
            assert key == "spoolman_enabled"
            return value

        with patch("backend.app.api.routes.settings.get_setting", fake):
            assert await svc._is_spoolman_mode(None) is expected

    @pytest.mark.asyncio
    async def test_a_failing_lookup_means_not_spoolman(self):
        async def boom(db, key):
            raise RuntimeError("db down")

        with patch("backend.app.api.routes.settings.get_setting", boom):
            assert await svc._is_spoolman_mode(None) is False


class TestParseNozzleDiameter:
    @pytest.mark.parametrize(
        ("raw", "expected"), [("0.4", 0.4), (0.6, 0.6), (0, None), (-1, None), ("x", None), (None, None)]
    )
    def test_only_positive_numbers_count(self, raw, expected):
        assert svc.parse_nozzle_diameter(raw) == expected
