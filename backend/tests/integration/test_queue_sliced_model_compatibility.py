"""The queue API never assigns a file to a printer or model it was not sliced for (#491)."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from backend.app.models.print_queue import PrintQueueItem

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
    items = (await db_session.execute(select(PrintQueueItem))).scalars().all()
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
async def test_bulk_update_rejects_incompatible_printer(async_client: AsyncClient, db_session, setup):
    p1s, h2s, archive = setup
    p1s_id = p1s.id
    response = await async_client.post("/api/v1/queue/", json={"archive_id": archive.id, "printer_id": p1s.id})
    item_id = response.json()["id"]

    response = await async_client.patch("/api/v1/queue/bulk", json={"item_ids": [item_id], "printer_id": h2s.id})

    assert response.status_code == 400
    assert response.json()["detail"] == MISMATCH
    assert await _targets(db_session) == [(p1s_id, None)]
