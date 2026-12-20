"""POST /api/v1/queue/filament-match: preview of the scheduler's filament match."""

import json
import zipfile
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from httpx import AsyncClient


def _write_3mf(path, filaments: str) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "Metadata/slice_info.config",
            f'<config><plate><metadata key="index" value="1"/>{filaments}</plate></config>',
        )


def _status(trays: list[dict]):
    return SimpleNamespace(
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
async def source(archive_factory, printer, tmp_path):
    path = tmp_path / "job.3mf"
    _write_3mf(
        path,
        '<filament id="1" type="PLA" color="#FF0000" tray_info_idx="GFA01" used_g="5"/>'
        '<filament id="2" type="PETG" color="#00FF00" tray_info_idx="GFG00" used_g="5"/>',
    )
    return await archive_factory(printer.id, file_path=str(path))


async def _post(async_client: AsyncClient, printer, archive, status, slots=()):
    with patch("backend.app.services.print_scheduler.printer_manager.get_status", return_value=status):
        return await async_client.post(
            "/api/v1/queue/filament-match",
            json={"printer_id": printer.id, "archive_id": archive.id, "plate_id": 1, "slots": list(slots)},
        )


@pytest.mark.asyncio
@pytest.mark.integration
async def test_returns_the_chosen_tray_and_the_mapping(async_client, printer, source):
    status = _status(
        [
            _tray(0, "PLA", "00FF00FF", "GFA01"),
            _tray(1, "PLA", "FF0000FF", "GFA01"),
            _tray(2, "PETG", "00FF00FF", "GFG00"),
        ]
    )

    response = await _post(async_client, printer, source, status)

    assert response.status_code == 200
    body = response.json()
    assert body["ams_mapping"] == [1, 2]
    first = body["slots"][0]
    assert first["slot_id"] == 1
    assert first["tray"]["global_tray_id"] == 1
    assert first["tray"]["color"] == "#FF0000FF"
    assert first["tray"]["tray_info_idx"] == "GFA01"
    assert first["tray"]["label"] == "Bambu PLA Matte #FF0000"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_slot_without_a_tray_is_null_and_flags_relax_the_checks(async_client, printer, source):
    status = _status([_tray(0, "PLA", "0000FFFF", "GFA00"), _tray(1, "PETG", "00FF00FF", "GFG00")])

    strict = (await _post(async_client, printer, source, status)).json()
    relaxed = (
        await _post(
            async_client,
            printer,
            source,
            status,
            slots=[{"slot_id": 1, "force_color_match": False, "force_series_match": False}],
        )
    ).json()

    assert strict["slots"][0]["tray"] is None
    assert strict["ams_mapping"] == [-1, 1]
    assert relaxed["slots"][0]["tray"]["global_tray_id"] == 0
    assert relaxed["ams_mapping"] == [0, 1]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_match_series_compares_the_series_and_off_compares_the_material(async_client, printer, source):
    # Slot 1 is Bambu PLA Matte, red. Tray 0: another PLA series, red. Tray 1: its series, green.
    status = _status([_tray(0, "PLA", "FF0000FF", "GFA00"), _tray(1, "PLA", "00FF00FF", "GFA01")])

    async def chosen(**flags):
        slots = [{"slot_id": 1, **flags}]
        body = (await _post(async_client, printer, source, status, slots=slots)).json()
        tray = body["slots"][0]["tray"]
        return tray and tray["global_tray_id"]

    assert await chosen() is None  # series and colour both on: nothing is both
    assert await chosen(force_series_match=False) == 0  # any PLA of this colour
    assert await chosen(force_color_match=False) == 1  # this series, any colour
    assert await chosen(force_series_match=False, force_color_match=False) == 0  # any PLA


@pytest.mark.asyncio
@pytest.mark.integration
async def test_a_pinned_tray_is_always_honoured_and_only_needs_the_same_material(async_client, printer, source):
    status = _status(
        [
            _tray(0, "PLA", "0000FFFF", "GFA00"),
            _tray(1, "PLA", "00FF00FF", "GFB00"),
            _tray(2, "PETG", "0000FFFF", "GFG00"),
        ]
    )

    async def pick(tray_id, **flags):
        slots = [{"slot_id": 1, "pinned_tray_id": tray_id, **flags}]
        return (await _post(async_client, printer, source, status, slots=slots)).json()["slots"][0]["tray"]

    # The job is red and no tray is, yet the pin wins with both checks on and with them off.
    assert (await pick(1))["global_tray_id"] == 1
    assert (await pick(1, force_color_match=False, force_series_match=False))["global_tray_id"] == 1
    # A pin of the wrong family, or to a tray that is not loaded, leaves the slot without a tray.
    assert await pick(2) is None
    assert await pick(7) is None


@pytest.mark.asyncio
@pytest.mark.integration
async def test_unknown_sources_and_unavailable_status(async_client, printer, source):

    assert (await _post(async_client, printer, SimpleNamespace(id=9999), _status([]))).status_code == 404
    assert (await _post(async_client, printer, source, None)).status_code == 409
    response = await async_client.post("/api/v1/queue/filament-match", json={"printer_id": printer.id})
    assert response.status_code == 422


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize("bad", ["4", True, -1, 1.5])
async def test_pinned_tray_id_must_be_a_non_negative_integer(async_client, printer, source, bad):
    response = await _post(
        async_client,
        printer,
        source,
        _status([_tray(0, "PLA", "FF0000FF")]),
        slots=[{"slot_id": 1, "pinned_tray_id": bad}],
    )
    assert response.status_code == 422


@pytest.mark.asyncio
@pytest.mark.integration
async def test_matched_and_eligible_trays_carry_the_series_aware_names(
    async_client, printer, archive_factory, tmp_path
):
    # The same white in two series: Matte is Ivory White, Basic is Jade White. Unknown ID and empty ID
    # read as hex, never a guessed name.
    path = tmp_path / "white.3mf"
    _write_3mf(path, '<filament id="1" type="PLA" color="#FFFFFF" tray_info_idx="GFA01" used_g="5"/>')
    archive = await archive_factory(printer.id, file_path=str(path))
    status = _status(
        [
            _tray(0, "PLA", "FFFFFFFF", "GFA01"),
            _tray(1, "PLA", "FFFFFFFF", "GFA00"),
            _tray(2, "PLA", "ABCDEFFF", "P9999"),
            _tray(3, "PLA", "00FF00FF", ""),
            _tray(4, "PETG", "FFFFFFFF", "GFG00"),
        ]
    )

    body = (await _post(async_client, printer, archive, status)).json()

    slot = body["slots"][0]
    assert slot["tray"]["global_tray_id"] == 0
    assert (slot["tray"]["series"], slot["tray"]["colour_name"]) == ("Bambu PLA Matte", "Ivory White")
    assert [
        (t["global_tray_id"], t["series"], t["colour_name"], t["colour_name_reason"], t["label"])
        for t in slot["eligible_trays"]
    ] == [
        (0, "Bambu PLA Matte", "Ivory White", None, "Bambu PLA Matte Ivory White"),
        (1, "Bambu PLA Basic", "Jade White", None, "Bambu PLA Basic Jade White"),
        (2, "PLA P9999", None, "unknown_series", "PLA P9999 #ABCDEF"),
        (3, "PLA", None, "unknown_series", "PLA #00FF00"),
    ]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_no_loaded_trays_means_no_eligible_trays(async_client, printer, source):
    body = (await _post(async_client, printer, source, _status([]))).json()
    assert [s["eligible_trays"] for s in body["slots"]] == [[], []]
    assert [s["tray"] for s in body["slots"]] == [None, None]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_preview_and_dispatch_share_the_pin_rule(async_client, printer, source, db_session):
    """A tray is offered for a pin exactly when the dispatch assignment honours a pin to it."""
    from backend.app.services.filament_match_service import assign_trays, job_slots

    status = _status(
        [
            _tray(0, "PLA", "0000FFFF", "GFA00"),
            _tray(1, "PLA", "00FF00FF", "GFB00"),
            _tray(2, "PETG", "0000FFFF", "GFG00"),
            _tray(3, "PA12-CF", "0000FFFF", "GFN04"),
        ]
    )
    body = (await _post(async_client, printer, source, status)).json()
    offered = {s["slot_id"]: {t["global_tray_id"] for t in s["eligible_trays"]} for s in body["slots"]}
    assert offered == {1: {0, 1}, 2: {2}}

    with patch("backend.app.services.print_scheduler.printer_manager.get_status", return_value=status):
        for slot_id, other in ((1, 2), (2, 1)):
            for tray_id in range(4):
                # The other slot is left free with its checks off, so only this slot's pin is in question.
                overrides = json.dumps(
                    [
                        {"slot_id": slot_id, "pinned_tray_id": tray_id},
                        {"slot_id": other, "force_color_match": False, "force_series_match": False},
                    ]
                )
                slots = await job_slots(
                    db_session, archive_id=source.id, library_file_id=None, plate_id=1, filament_overrides=overrides
                )
                mapping, _reason = await assign_trays(db_session, printer.id, slots)
                honoured = mapping is not None and mapping[slot_id - 1] == tray_id
                assert honoured == (tray_id in offered[slot_id]), (slot_id, tray_id)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_library_file_source_is_previewed_like_an_archive(async_client, printer, tmp_path, db_session):
    from backend.app.models.library import LibraryFile

    path = tmp_path / "lib.3mf"
    _write_3mf(path, '<filament id="1" type="PLA" color="#FF0000" tray_info_idx="GFA01" used_g="5"/>')
    lib = LibraryFile(filename="lib.3mf", file_path=str(path), file_type="3mf", file_size=1)
    db_session.add(lib)
    await db_session.commit()
    await db_session.refresh(lib)

    with patch(
        "backend.app.services.print_scheduler.printer_manager.get_status",
        return_value=_status([_tray(3, "PLA", "FF0000FF", "GFA01")]),
    ):
        response = await async_client.post(
            "/api/v1/queue/filament-match",
            json={"printer_id": printer.id, "library_file_id": lib.id, "plate_id": 1},
        )

    assert response.status_code == 200
    assert response.json()["ams_mapping"] == [3]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_unknown_library_file_and_unknown_printer_are_404(async_client, printer, source):
    status = _status([])
    with patch("backend.app.services.print_scheduler.printer_manager.get_status", return_value=status):
        missing_file = await async_client.post(
            "/api/v1/queue/filament-match", json={"printer_id": printer.id, "library_file_id": 987654}
        )
        missing_printer = await async_client.post(
            "/api/v1/queue/filament-match", json={"printer_id": 987654, "archive_id": source.id}
        )

    assert missing_file.status_code == 404
    assert missing_file.json()["detail"] == "Library file not found"
    assert missing_printer.status_code == 404
    assert missing_printer.json()["detail"] == "Printer not found"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_a_slot_the_file_does_not_have_is_422_and_named(async_client, printer, source):
    status = _status([_tray(0, "PLA", "FF0000FF", "GFA01")])

    response = await _post(
        async_client,
        printer,
        source,
        status,
        slots=[{"slot_id": 1}, {"slot_id": 7}, {"slot_id": 3}],
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Slot IDs not in the file: 3, 7"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_settings_for_the_files_own_slots_are_still_accepted(async_client, printer, source):
    status = _status([_tray(0, "PLA", "FF0000FF", "GFA01"), _tray(1, "PETG", "00FF00FF", "GFG00")])

    response = await _post(async_client, printer, source, status, slots=[{"slot_id": 2, "force_color_match": False}])

    assert response.status_code == 200
    assert [s["slot_id"] for s in response.json()["slots"]] == [1, 2]
