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
async def test_series_and_colour_rules_come_from_the_slot_settings(async_client, printer, make_item):
    strict = await make_item(PLA_RED)
    relaxed = await make_item(
        PLA_RED, overrides=[{"slot_id": 1, "force_color_match": False, "force_series_match": False}]
    )

    ids = await _ids(async_client, printer, _status([_tray(0, "PLA", "0000FFFF", "GFA01")]))

    assert strict.id not in ids
    assert ids == [relaxed.id]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_the_three_intents_pick_their_jobs(async_client, printer, make_item):
    """Exact product and colour; any series of this colour; any series any colour."""
    exact = await make_item(PLA_RED)  # both on (the default)
    any_series = await make_item(PLA_RED, overrides=[{"slot_id": 1, "force_series_match": False}])
    anything = await make_item(
        PLA_RED, overrides=[{"slot_id": 1, "force_series_match": False, "force_color_match": False}]
    )
    this_series_any_colour = await make_item(PLA_RED, overrides=[{"slot_id": 1, "force_color_match": False}])
    other_material = await make_item(
        PLA_RED.replace('type="PLA"', 'type="PETG"'),
        overrides=[{"slot_id": 1, "force_series_match": False, "force_color_match": False}],
    )

    async def fits(*trays):
        return await _ids(async_client, printer, _status(list(trays)))

    # Same series (GFA00), same colour: every PLA job fits, the PETG one never does.
    assert await fits(_tray(0, "PLA", "FF0000FF", "GFA00")) == [
        exact.id,
        any_series.id,
        anything.id,
        this_series_any_colour.id,
    ]
    # Another series, same colour: the exact job and the series-only job drop out.
    assert await fits(_tray(0, "PLA", "FF0000FF", "GFL03")) == [any_series.id, anything.id]
    # Same series, another colour.
    assert await fits(_tray(0, "PLA", "0000FFFF", "GFA00")) == [anything.id, this_series_any_colour.id]
    # Another series and another colour: only the any-any job.
    assert await fits(_tray(0, "PLA", "0000FFFF", "GFL03")) == [anything.id]
    assert other_material.id not in await fits(_tray(0, "PLA", "FF0000FF", "GFA00"))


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


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize("printer_id", [0, 9999])
async def test_unknown_printer_is_404_not_every_item(async_client, make_item, printer_id):
    await make_item(PLA_RED)

    response = await async_client.get("/api/v1/queue/", params={"compatible": "true", "printer_id": printer_id})

    assert response.status_code == 404


@pytest.mark.asyncio
@pytest.mark.integration
async def test_nozzle_is_checked_before_material(async_client, printer, make_item):
    # Nozzle and material both fail: the job is left out, and the hold dispatch gives is the nozzle's.
    from backend.app.services.filament_match_service import check_fit
    from backend.app.services.filament_matcher import JobSlot

    await make_item(PETG_GREEN, nozzle=0.6)
    status = _status([_tray(0, "PLA", "FF0000FF", "GFA00")])
    petg = JobSlot(slot_id=1, type="PETG", tray_info_idx="GFG00", color="#00FF00", nozzle_id=None)

    assert await _ids(async_client, printer, status) == []
    with patch("backend.app.services.print_scheduler.printer_manager.get_status", return_value=status):
        assert await check_fit(None, printer.id, [petg], 0.6) == "Nozzle not available: 0.6 mm"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_model_based_item_is_checked_for_the_printers_model(async_client, printer, make_item, db_session):
    item = await make_item(PLA_RED)
    other = await make_item(PETG_GREEN)
    for i in (item, other):
        i.printer_id = None
        i.target_model = printer.model
    await db_session.commit()

    ids = await _ids(async_client, printer, _status([_tray(0, "PLA", "FF0000FF", "GFA00")]))

    assert ids == [item.id]


@pytest.fixture
async def variant_item(db_session, printer, tmp_path):
    from backend.app.models.library import LibraryFile
    from backend.app.models.print_queue import PrintQueueVariant

    async def _make(model: str, filaments: str, name: str, item=None):
        path = tmp_path / f"{name}.3mf"
        _write_3mf(path, filaments)
        lib = LibraryFile(filename=f"{name}.3mf", file_path=str(path), file_size=1, file_type="3mf", file_metadata={})
        db_session.add(lib)
        await db_session.commit()
        if item is None:
            item = PrintQueueItem(printer_id=None, target_model=model, status="pending", position=50)
            db_session.add(item)
            await db_session.commit()
        db_session.add(
            PrintQueueVariant(queue_item_id=item.id, library_file_id=lib.id, target_model=model, plate_id=1, position=0)
        )
        await db_session.commit()
        return item

    return _make


@pytest.mark.asyncio
@pytest.mark.integration
async def test_cross_model_item_fits_by_the_candidate_for_this_printers_model(
    async_client, printer, variant_item, db_session
):
    # The item holds no file of its own; its candidates do. The printer is an X1C.
    fits = await variant_item(printer.model, PLA_RED, "fits")
    misses = await variant_item(printer.model, PETG_GREEN, "misses")
    elsewhere = await variant_item("H2D", PLA_RED, "elsewhere")

    ids = await _ids(async_client, printer, _status([_tray(0, "PLA", "FF0000FF", "GFA00")]))

    assert fits.id in ids
    assert misses.id not in ids
    assert elsewhere.id not in ids


@pytest.mark.asyncio
@pytest.mark.integration
async def test_read_own_user_only_sees_their_own_compatible_items(async_client, printer, make_item, db_session):
    admin = await async_client.post(
        "/api/v1/auth/setup",
        json={"auth_enabled": True, "admin_username": "compatadmin", "admin_password": "AdminPass1!"},
    )
    assert admin.status_code == 200
    token = (
        await async_client.post("/api/v1/auth/login", json={"username": "compatadmin", "password": "AdminPass1!"})
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    groups = (await async_client.get("/api/v1/groups/", headers=headers)).json()
    operators = next(g for g in groups if g["name"] == "Operators")
    created = await async_client.post(
        "/api/v1/users/",
        headers=headers,
        json={"username": "compatop", "password": "Operatorpass1!", "group_ids": [operators["id"]]},
    )
    op_token = (
        await async_client.post("/api/v1/auth/login", json={"username": "compatop", "password": "Operatorpass1!"})
    ).json()["access_token"]
    mine = await make_item(PLA_RED)
    theirs = await make_item(PLA_RED)
    other_misses = await make_item(PETG_GREEN)
    mine.created_by_id = created.json()["id"]
    other_misses.created_by_id = created.json()["id"]
    await db_session.commit()

    with patch(
        "backend.app.services.print_scheduler.printer_manager.get_status",
        return_value=_status([_tray(0, "PLA", "FF0000FF", "GFA00")]),
    ):
        response = await async_client.get(
            "/api/v1/queue/",
            params={"printer_id": printer.id, "status": "pending", "compatible": "true"},
            headers={"Authorization": f"Bearer {op_token}"},
        )

    assert response.status_code == 200
    assert [i["id"] for i in response.json()] == [mine.id]
    assert theirs.id not in [i["id"] for i in response.json()]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_cross_model_item_shows_on_a_later_candidates_printer(
    async_client, printer, variant_item, printer_factory, db_session
):
    # First candidate is for H2D (so the item's own target_model is H2D); the printer is an X1C.
    item = await variant_item("H2D", PLA_RED, "first")
    await variant_item(printer.model, PLA_RED, "second", item=item)
    status = _status([_tray(0, "PLA", "FF0000FF", "GFA00")])

    assert await _ids(async_client, printer, status) == [item.id]
    # The unfiltered list keeps its old rule: the item is not listed for the X1C.
    with patch("backend.app.services.print_scheduler.printer_manager.get_status", return_value=status):
        plain = await async_client.get("/api/v1/queue/", params={"printer_id": printer.id, "status": "pending"})
    assert item.id not in [i["id"] for i in plain.json()]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_variant_model_is_compared_case_insensitively(async_client, printer, variant_item):
    item = await variant_item(printer.model.lower(), PLA_RED, "lower")

    assert await _ids(async_client, printer, _status([_tray(0, "PLA", "FF0000FF", "GFA00")])) == [item.id]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_every_matching_candidate_is_tried_not_just_the_first(async_client, printer, variant_item):
    # Two candidates for this model: the first misses on material, the second fits.
    item = await variant_item(printer.model, PETG_GREEN, "miss")
    await variant_item(printer.model, PLA_RED, "hit", item=item)

    assert await _ids(async_client, printer, _status([_tray(0, "PLA", "FF0000FF", "GFA00")])) == [item.id]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_candidate_for_another_model_that_would_fit_is_ignored(async_client, printer, variant_item):
    # Without the model comparison this would be shown: its file fits the loaded PLA.
    first = await variant_item("H2D", PLA_RED, "h2d")
    await variant_item("H2S", PLA_RED, "h2s", item=first)

    assert await _ids(async_client, printer, _status([_tray(0, "PLA", "FF0000FF", "GFA00")])) == []


@pytest.mark.asyncio
@pytest.mark.integration
async def test_only_this_models_candidates_decide_when_another_models_would_fit(async_client, printer, variant_item):
    # The item is listed (its X1C candidate is PETG, not loaded), but its H2D candidate would fit
    # the loaded PLA. Dispatch would never put the H2D file on this printer, so the card must not either.
    item = await variant_item(printer.model, PETG_GREEN, "x1c-miss")
    await variant_item("H2D", PLA_RED, "h2d-fit", item=item)

    assert await _ids(async_client, printer, _status([_tray(0, "PLA", "FF0000FF", "GFA00")])) == []


@pytest.mark.asyncio
@pytest.mark.integration
async def test_later_candidates_model_is_matched_case_insensitively_in_the_list(async_client, printer, variant_item):
    # The item's own target_model (H2D) does not match, so only the variant clause can admit it,
    # and its model differs from the printer's only in case.
    item = await variant_item("H2D", PLA_RED, "first")
    await variant_item(printer.model.lower(), PLA_RED, "second", item=item)

    assert await _ids(async_client, printer, _status([_tray(0, "PLA", "FF0000FF", "GFA00")])) == [item.id]
