"""The queue-wide manual hold (#338): API, permissions and the dispatch gate."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.models.print_queue import PrintQueueItem
from backend.app.services.chamber_heat_soak import ChamberHeatSoak, utcnow
from backend.app.services.print_scheduler import PrintScheduler
from backend.app.services.queue_hold import is_queue_held, set_queue_held

URL = "/api/v1/queue/hold"


@pytest.fixture
async def queued_item(printer_factory, db_session):
    printer = await printer_factory()
    item = PrintQueueItem(printer_id=printer.id, status="pending", position=1)
    db_session.add(item)
    await db_session.commit()
    return item


async def _login(client: AsyncClient, username: str, password: str) -> dict:
    response = await client.post("/api/v1/auth/login", json={"username": username, "password": password})
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.mark.asyncio
async def test_hold_is_stored_and_released_without_touching_jobs(async_client: AsyncClient, queued_item, db_session):
    assert (await async_client.get(URL)).json() == {"held": False}

    response = await async_client.put(URL, json={"held": True})
    assert response.status_code == 200
    assert response.json() == {"held": True}
    assert (await async_client.get(URL)).json() == {"held": True}
    # Stored in the database, so a restart does not release it.
    assert await is_queue_held(db_session)

    await db_session.refresh(queued_item)
    assert (queued_item.status, queued_item.position, queued_item.manual_start) == ("pending", 1, False)

    assert (await async_client.put(URL, json={"held": False})).json() == {"held": False}
    assert not await is_queue_held(db_session)


@pytest.mark.asyncio
async def test_only_holders_of_the_permission_can_change_the_hold(async_client: AsyncClient):
    await async_client.post(
        "/api/v1/auth/setup",
        json={"auth_enabled": True, "admin_username": "holdadmin", "admin_password": "AdminPass1!"},
    )
    admin = await _login(async_client, "holdadmin", "AdminPass1!")
    groups = {g["name"]: g["id"] for g in (await async_client.get("/api/v1/groups/", headers=admin)).json()}
    for name, group in (("holdviewer", "Viewers"), ("holdoperator", "Operators")):
        await async_client.post(
            "/api/v1/users/",
            headers=admin,
            json={"username": name, "password": "UserPass1!", "group_ids": [groups[group]]},
        )
    viewer = await _login(async_client, "holdviewer", "UserPass1!")
    operator = await _login(async_client, "holdoperator", "UserPass1!")

    assert (await async_client.put(URL, json={"held": True}, headers=viewer)).status_code == 403
    assert (await async_client.put(URL, json={"held": True})).status_code == 401
    # Operators may only update their own jobs, and the hold stops everyone's.
    assert (await async_client.put(URL, json={"held": True}, headers=operator)).status_code == 403
    assert (await async_client.put(URL, json={"held": True}, headers=admin)).status_code == 200
    assert (await async_client.get(URL, headers=viewer)).json() == {"held": True}


@pytest.mark.asyncio
async def test_scheduler_launches_nothing_while_held(queued_item, db_session, test_engine):
    scheduler = PrintScheduler()
    await set_queue_held(db_session, True)
    with (
        patch(
            "backend.app.services.print_scheduler.async_session",
            async_sessionmaker(test_engine, expire_on_commit=False),
        ),
        patch.object(scheduler, "_launch_uploads") as launch,
        patch.object(scheduler, "_check_auto_drying", new=AsyncMock()) as drying,
    ):
        assert await scheduler.check_queue() is False
    launch.assert_not_called()
    drying.assert_awaited_once()

    # A job selected just before the hold cannot be claimed either.
    assert await scheduler._claim_for_dispatch(db_session, queued_item.id) is False
    await set_queue_held(db_session, False)
    assert await scheduler._claim_for_dispatch(db_session, queued_item.id) is True


@pytest.mark.asyncio
async def test_heat_soak_cannot_start_while_held(queued_item, db_session):
    queued_item.chamber_heat_soak = True
    await db_session.commit()
    await set_queue_held(db_session, True)

    assert await ChamberHeatSoak().stage(db_session, queued_item) is False

    await db_session.refresh(queued_item)
    assert queued_item.status == "pending"


@pytest.mark.asyncio
async def test_hold_returns_model_assigned_jobs_to_the_pool(queued_item, printer_factory, db_session, test_engine):
    other = await printer_factory()
    model_job = PrintQueueItem(
        printer_id=other.id, target_model="X1C", status="pending", position=2, waiting_reason="Busy: Printer"
    )
    queued_item.waiting_reason = "Material not available: PLA #FF0000"
    db_session.add(model_job)
    await db_session.commit()
    await set_queue_held(db_session, True)
    scheduler = PrintScheduler()
    with (
        patch(
            "backend.app.services.print_scheduler.async_session",
            async_sessionmaker(test_engine, expire_on_commit=False),
        ),
        patch.object(scheduler, "_check_auto_drying", new=AsyncMock()),
    ):
        await scheduler.check_queue()

    await db_session.refresh(model_job)
    await db_session.refresh(queued_item)
    assert model_job.printer_id is None
    # A stale "busy" goes; a reason that needs a person stays.
    assert model_job.waiting_reason is None
    assert queued_item.waiting_reason == "Material not available: PLA #FF0000"
    # A job the user put on one printer stays there.
    assert queued_item.printer_id is not None


@pytest.mark.asyncio
async def test_resetting_settings_does_not_release_the_hold(async_client: AsyncClient):
    await async_client.put(URL, json={"held": True})

    assert (await async_client.post("/api/v1/settings/reset")).status_code == 200

    assert (await async_client.get(URL)).json() == {"held": True}


@pytest.mark.asyncio
async def test_releasing_the_hold_wakes_the_scheduler(async_client: AsyncClient):
    with patch("backend.app.services.print_scheduler.scheduler.wake") as wake:
        await async_client.put(URL, json={"held": True})
        wake.assert_not_called()
        await async_client.put(URL, json={"held": False})
        wake.assert_called_once()


@pytest.mark.asyncio
async def test_hold_set_during_a_power_on_prevents_the_next(db_session, printer_factory, test_engine):
    for position in (1, 2):
        printer = await printer_factory()
        db_session.add(PrintQueueItem(printer_id=printer.id, status="pending", position=position))
    await db_session.commit()
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)

    async def hold_while_booting(*_args):
        async with sessions() as db:
            await set_queue_held(db, True)
        return False

    scheduler = PrintScheduler()
    plug = SimpleNamespace(id=1, auto_on=True, enabled=True)
    with (
        patch("backend.app.services.print_scheduler.async_session", sessions),
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", return_value=False),
        patch.object(scheduler, "_get_smart_plugs", new=AsyncMock(return_value=[plug])),
        patch.object(scheduler, "_pick_power_plug", return_value=plug),
        patch.object(scheduler, "_power_on_and_wait", new=AsyncMock(side_effect=hold_while_booting)) as power_on,
        patch.object(scheduler, "_check_auto_drying", new=AsyncMock()),
    ):
        await scheduler.check_queue()

    power_on.assert_awaited_once()
