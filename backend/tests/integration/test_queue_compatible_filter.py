"""GET /api/v1/queue/?printer_id=N&compatible=true: the printer card's queue, from the fit check."""

import json
import zipfile
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from backend.app.models.print_queue import PrintQueueItem


def _write_3mf(path, filaments: str) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "Metadata/slice_info.config",
            f'<config><plate><metadata key="index" value="1"/>{filaments}</plate></config>',
        )


def _status(trays: list[dict], nozzles: tuple[str, ...] = ("0.4",)):
    return SimpleNamespace(
        nozzles=[SimpleNamespace(nozzle_diameter=d) for d in nozzles],
        nozzle_rack=[],
        raw_data={"ams": [{"id": 0, "tray": trays}], "vt_tray": []},
        ams_filament_backup=None,
        fila_switch=None,
    )


def _tray(tray_id: int, tray_type: str, color: str, idx: str = ""):
    return {"id": tray_id, "tray_type": tray_type, "tray_color": color, "tray_info_idx": idx}


@pytest.fixture
async def printer(printer_factory):
    return await printer_factory()


@pytest.fixture
def make_item(db_session, archive_factory, printer, tmp_path):
    counter = [0]

    async def _make(filaments: str, *, nozzle: float | None = None, overrides: list[dict] | None = None):
        counter[0] += 1
        path = tmp_path / f"job{counter[0]}.3mf"
        _write_3mf(path, filaments)
        archive = await archive_factory(printer.id, file_path=str(path), nozzle_diameter=nozzle)
        item = PrintQueueItem(
            printer_id=printer.id,
            archive_id=archive.id,
            plate_id=1,
            status="pending",
            position=counter[0],
            filament_overrides=json.dumps(overrides) if overrides is not None else None,
        )
        db_session.add(item)
        await db_session.commit()
        await db_session.refresh(item)
        return item

    return _make


PLA_RED = '<filament id="1" type="PLA" color="#FF0000" tray_info_idx="GFA00" used_g="5"/>'
PETG_GREEN = '<filament id="1" type="PETG" color="#00FF00" tray_info_idx="GFG00" used_g="5"/>'


async def _ids(async_client, printer, status, **params):
    query = {"printer_id": printer.id, "status": "pending", "compatible": "true", **params}
    with patch("backend.app.services.print_scheduler.printer_manager.get_status", return_value=status):
        response = await async_client.get("/api/v1/queue/", params=query)
    assert response.status_code == 200
    return [i["id"] for i in response.json()]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_unfiltered_list_is_unchanged(async_client, printer, make_item):
    red = await make_item(PLA_RED)
    green = await make_item(PETG_GREEN)

    with patch(
        "backend.app.services.print_scheduler.printer_manager.get_status",
        return_value=_status([_tray(0, "PLA", "FF0000FF", "GFA00")]),
    ):
        response = await async_client.get("/api/v1/queue/", params={"printer_id": printer.id})

    assert [i["id"] for i in response.json()] == [red.id, green.id]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_material_miss_is_left_out_and_order_is_kept(async_client, printer, make_item):
    first = await make_item(PLA_RED)
    await make_item(PETG_GREEN)
    third = await make_item(PLA_RED)

    ids = await _ids(async_client, printer, _status([_tray(0, "PLA", "FF0000FF", "GFA00")]))

    assert ids == [first.id, third.id]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_colour_and_finish_rules_come_from_the_slot_settings(async_client, printer, make_item):
    strict = await make_item(PLA_RED)
    relaxed = await make_item(
        PLA_RED, overrides=[{"slot_id": 1, "force_color_match": False, "force_finish_match": False}]
    )

    ids = await _ids(async_client, printer, _status([_tray(0, "PLA", "0000FFFF", "GFA01")]))

    assert strict.id not in ids
    assert ids == [relaxed.id]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_nozzle_mismatch_is_left_out(async_client, printer, make_item):
    sliced_04 = await make_item(PLA_RED, nozzle=0.4)
    await make_item(PLA_RED, nozzle=0.6)
    unknown = await make_item(PLA_RED, nozzle=None)

    ids = await _ids(async_client, printer, _status([_tray(0, "PLA", "FF0000FF", "GFA00")]))

    assert ids == [sliced_04.id, unknown.id]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_pinned_slot_is_honoured_not_re_matched(async_client, printer, make_item):
    # Tray 1 is the right colour, but the pin forces tray 0 (same family, wrong colour): still fits.
    pinned_ok = await make_item(PLA_RED, overrides=[{"slot_id": 1, "pinned_tray_id": 0}])
    # A pin on a tray of another material, or one that is not loaded, cannot be honoured.
    pinned_wrong_family = await make_item(PLA_RED, overrides=[{"slot_id": 1, "pinned_tray_id": 2}])
    pinned_missing = await make_item(PLA_RED, overrides=[{"slot_id": 1, "pinned_tray_id": 3}])
    status = _status(
        [
            _tray(0, "PLA", "0000FFFF", "GFA00"),
            _tray(1, "PLA", "FF0000FF", "GFA00"),
            _tray(2, "PETG", "FF0000FF", "GFG00"),
        ]
    )

    ids = await _ids(async_client, printer, status)

    assert ids == [pinned_ok.id]
    assert pinned_wrong_family.id not in ids and pinned_missing.id not in ids


@pytest.mark.asyncio
@pytest.mark.integration
async def test_unknown_printer_status_does_not_hide_jobs(async_client, printer, make_item):
    # check_fit does not judge without a status (a briefly silent printer must not empty the card);
    # only dispatch holds then. The card follows check_fit.
    item = await make_item(PLA_RED, nozzle=0.6)

    assert await _ids(async_client, printer, None) == [item.id]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_job_with_unreadable_file_is_left_out(async_client, printer, make_item, db_session):
    from sqlalchemy import update

    from backend.app.models.archive import PrintArchive

    item = await make_item(PLA_RED)
    await db_session.execute(
        update(PrintArchive).where(PrintArchive.id == item.archive_id).values(file_path="archives/missing.3mf")
    )
    await db_session.commit()

    assert await _ids(async_client, printer, _status([_tray(0, "PLA", "FF0000FF", "GFA00")])) == []


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize("params", [{}, {"printer_id": -1}])
async def test_compatible_needs_a_real_printer(async_client, params):
    response = await async_client.get("/api/v1/queue/", params={"compatible": "true", **params})

    assert response.status_code == 400
