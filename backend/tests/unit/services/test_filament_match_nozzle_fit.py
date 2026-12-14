"""The nozzle step of the job-fit check (#436).

``check_fit`` and ``assign_trays`` first ask whether the sliced nozzle diameter is mounted or in an
H2C rack position (rounded to 0.01 mm, equality, unknown passes), then whether every slot has a tray.
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from backend.app.services import filament_match_service as svc
from backend.app.services.filament_match_service import assign_trays, check_fit, nozzle_hold_reason
from backend.app.services.filament_matcher import JobSlot


def _status(*diameters: str, rack=None, trays=()):
    return SimpleNamespace(
        nozzles=[SimpleNamespace(nozzle_diameter=d) for d in diameters],
        nozzle_rack=rack or [],
        raw_data={"ams": [{"id": 0, "tray": list(trays)}], "vt_tray": []},
        ams_filament_backup=None,
        fila_switch=None,
    )


def test_mismatch_holds_with_exact_message():
    assert nozzle_hold_reason(0.4, _status("0.2")) == "Nozzle not available: 0.4 mm"


def test_matching_nozzle_passes():
    assert nozzle_hold_reason(0.4, _status("0.4")) is None


def test_float_noise_matches_after_rounding():
    assert nozzle_hold_reason(0.4, _status("0.40000001")) is None
    assert nozzle_hold_reason(0.40000001, _status("0.4")) is None


def test_adjacent_size_does_not_match():
    assert nozzle_hold_reason(0.4, _status("0.45")) == "Nozzle not available: 0.4 mm"
    assert nozzle_hold_reason(0.45, _status("0.4")) == "Nozzle not available: 0.45 mm"


def test_dual_nozzle_either_passes():
    assert nozzle_hold_reason(0.6, _status("0.4", "0.6")) is None
    assert nozzle_hold_reason(0.8, _status("0.4", "0.6")) == "Nozzle not available: 0.8 mm"


def test_h2c_rack_fixture_counts():
    from tests.unit.test_scheduler_nozzle_mismatch import _h2c_state

    assert nozzle_hold_reason(0.6, _h2c_state()) is None
    assert nozzle_hold_reason(0.8, _h2c_state()) == "Nozzle not available: 0.8 mm"


def test_rack_nozzle_counts():
    status = _status("0.4", "0.4", rack=[{"id": 21, "diameter": "0.2"}])
    assert nozzle_hold_reason(0.2, status) is None
    assert nozzle_hold_reason(0.8, status) == "Nozzle not available: 0.8 mm"


@pytest.mark.parametrize("sliced", [None, 0, "", "abc"])
def test_unknown_sliced_diameter_passes(sliced):
    assert nozzle_hold_reason(sliced, _status("0.4")) is None


@pytest.mark.parametrize("status", [None, SimpleNamespace(), _status(), _status("", "")])
def test_printer_without_reported_nozzles_passes(status):
    assert nozzle_hold_reason(0.6, status) is None


# ---------------------------------------------------------------------------
# check_fit and assign_trays: the nozzle comes before the material
# ---------------------------------------------------------------------------

PLA_TRAY = {"id": 0, "tray_type": "PLA", "tray_color": "FF0000FF", "tray_info_idx": "GFA00"}
SLOT = JobSlot(slot_id=1, type="PLA", match_finish=False, match_colour=False)
PETG_SLOT = JobSlot(slot_id=1, type="PETG", match_finish=False, match_colour=False)
NOZZLE = "Nozzle not available: 0.6 mm"
MATERIAL = "Material not available: PETG"


@pytest.fixture
def printer():
    holder = SimpleNamespace(status=None)
    with (
        patch.object(svc.printer_manager, "get_status", side_effect=lambda _pid: holder.status),
        patch.object(svc, "_prefer_lowest_enabled", return_value=False),
    ):
        yield holder


@pytest.mark.parametrize(
    ("installed", "slots", "expected"),
    [
        ("0.6", [PETG_SLOT], MATERIAL),  # nozzle fits, material missing
        ("0.4", [SLOT], NOZZLE),  # nozzle missing, material fits
        ("0.4", [PETG_SLOT], NOZZLE),  # both fail: the nozzle is the reason
        ("0.4", [], NOZZLE),  # no slots: the nozzle still comes first
        ("0.6", [], "Filament requirements unavailable"),
        ("0.6", [SLOT], None),
    ],
)
async def test_check_fit_order(printer, db_session, installed, slots, expected):
    printer.status = _status(installed, trays=[PLA_TRAY])

    assert await check_fit(db_session, 1, slots, 0.6) == expected


async def test_check_fit_without_a_sliced_nozzle_only_checks_the_material(printer, db_session):
    printer.status = _status("0.4", trays=[PLA_TRAY])

    assert await check_fit(db_session, 1, [SLOT]) is None
    assert await check_fit(db_session, 1, [PETG_SLOT]) == MATERIAL


async def test_check_fit_without_printer_status_is_not_a_nozzle_hold(printer, db_session):
    printer.status = None

    assert await check_fit(db_session, 1, [SLOT], 0.6) is None


async def test_assign_trays_rechecks_the_nozzle_first(printer, db_session):
    printer.status = _status("0.4", trays=[PLA_TRAY])

    assert await assign_trays(db_session, 1, [SLOT], 0.6) == (None, NOZZLE)
    assert await assign_trays(db_session, 1, [SLOT], 0.4) == ([0], None)
