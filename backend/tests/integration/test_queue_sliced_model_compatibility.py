"""The queue API never assigns a file to a printer or model it was not sliced for (#491)."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem, PrintQueueVariant

MISMATCH = "File was sliced for P1S and cannot be dispatched to H2S printers"


@pytest.fixture
async def setup(printer_factory, archive_factory):
    p1s = await printer_factory(name="P1S-1", serial_number="00M000000000001", model="P1S")
    h2s = await printer_factory(name="H2S-1", serial_number="00M000000000002", model="H2S")
    archive = await archive_factory(p1s.id, sliced_for_model="P1S")
    return p1s, h2s, archive


async def _queued_item(client: AsyncClient, archive_id: int) -> int:
    response = await client.post("/api/v1/queue/", json={"archive_id": archive_id, "target_model": "P1S"})
    assert response.status_code == 200, response.text
    return response.json()["id"]


async def _targets(db_session):
    db_session.expire_all()
    items = (await db_session.execute(select(PrintQueueItem).order_by(PrintQueueItem.id))).scalars().all()
    return [(item.printer_id, item.target_model) for item in items]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_add_rejects_incompatible_target_model(async_client: AsyncClient, db_session, setup):
    *_, archive = setup

    response = await async_client.post("/api/v1/queue/", json={"archive_id": archive.id, "target_model": "H2S"})

    assert response.status_code == 400
    assert response.json()["detail"] == MISMATCH
    assert await _targets(db_session) == []


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize("target", ["printer", "model"])
async def test_update_rejects_incompatible_target(async_client: AsyncClient, db_session, setup, target):
    _, h2s, archive = setup
    item_id = await _queued_item(async_client, archive.id)
    change = {"printer_id": h2s.id, "target_model": None} if target == "printer" else {"target_model": "H2S"}

    response = await async_client.patch(f"/api/v1/queue/{item_id}", json=change)

    assert response.status_code == 400
    assert response.json()["detail"] == MISMATCH
    assert await _targets(db_session) == [(None, "P1S")]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_library_file_source_is_checked_on_add_and_update(async_client: AsyncClient, db_session, setup):
    _, h2s, _ = setup
    library_file = LibraryFile(
        filename="bracket.gcode.3mf",
        file_path="/test/bracket.gcode.3mf",
        file_size=1,
        file_type="3mf",
        file_metadata={"sliced_for_model": "P1S"},
    )
    db_session.add(library_file)
    await db_session.commit()
    file_id, h2s_id = library_file.id, h2s.id

    refused = await async_client.post("/api/v1/queue/", json={"library_file_id": file_id, "target_model": "H2S"})
    added = await async_client.post("/api/v1/queue/", json={"library_file_id": file_id, "target_model": "P1S"})
    moved = await async_client.patch(
        f"/api/v1/queue/{added.json()['id']}", json={"printer_id": h2s_id, "target_model": None}
    )

    assert refused.status_code == 400
    assert moved.status_code == 400
    assert moved.json()["detail"] == MISMATCH
    assert await _targets(db_session) == [(None, "P1S")]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_bulk_update_rejects_printer_for_a_job_with_alternatives(async_client: AsyncClient, db_session, setup):
    p1s, *_ = setup
    library_file = LibraryFile(filename="a.gcode.3mf", file_path="/test/a.gcode.3mf", file_size=1, file_type="3mf")
    item = PrintQueueItem(position=1, status="pending", target_model="P1S")
    db_session.add_all([library_file, item])
    await db_session.flush()
    db_session.add(
        PrintQueueVariant(queue_item_id=item.id, library_file_id=library_file.id, target_model="P1S", position=0)
    )
    await db_session.commit()
    item_id, p1s_id = item.id, p1s.id

    response = await async_client.patch("/api/v1/queue/bulk", json={"item_ids": [item_id], "printer_id": p1s_id})

    assert response.status_code == 400
    assert "printer alternatives" in response.json()["detail"]
    assert await _targets(db_session) == [(None, "P1S")]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_bulk_update_rejects_incompatible_printer(async_client: AsyncClient, db_session, setup):
    p1s, h2s, archive = setup
    p1s_id = p1s.id
    # A compatible item listed first must not be moved either.
    fine = PrintQueueItem(position=5, status="pending", target_model="H2S")
    db_session.add(fine)
    await db_session.commit()
    fine_id = fine.id
    response = await async_client.post("/api/v1/queue/", json={"archive_id": archive.id, "printer_id": p1s.id})
    item_id = response.json()["id"]

    response = await async_client.patch(
        "/api/v1/queue/bulk", json={"item_ids": [fine_id, item_id], "printer_id": h2s.id}
    )

    assert response.status_code == 400
    assert response.json()["detail"] == MISMATCH
    assert await _targets(db_session) == [(None, "H2S"), (p1s_id, None)]
