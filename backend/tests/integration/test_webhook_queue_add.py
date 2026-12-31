"""Default force-colour behavior for webhook queue creation."""

import json
import zipfile

import pytest
from httpx import AsyncClient


@pytest.fixture
async def webhook_queue_setup(db_session, tmp_path):
    from backend.app.core.auth import generate_api_key
    from backend.app.models.api_key import APIKey
    from backend.app.models.archive import PrintArchive
    from backend.app.models.printer import Printer

    source = tmp_path / "webhook.3mf"
    with zipfile.ZipFile(source, "w") as zf:
        zf.writestr(
            "Metadata/slice_info.config",
            '<config><plate><metadata key="index" value="1"/>'
            '<filament id="1" type="PLA" color="#00FF00" used_g="5"/>'
            "</plate></config>",
        )

    printer = Printer(
        name="Webhook Printer",
        ip_address="192.168.1.70",
        serial_number="WEBHOOK0001",
        access_code="12345678",
        model="P1S",
    )
    archive = PrintArchive(
        filename="webhook.3mf",
        print_name="Webhook",
        file_path=str(source),
        file_size=source.stat().st_size,
        content_hash="webhook-force-color",
        status="completed",
    )
    full_key, key_hash, key_prefix = generate_api_key()
    api_key = APIKey(
        name="webhook-queue-key",
        key_hash=key_hash,
        key_prefix=key_prefix,
        can_queue=True,
        can_read_status=True,
        enabled=True,
    )
    db_session.add_all([printer, archive, api_key])
    await db_session.commit()
    return full_key, printer, archive


@pytest.mark.asyncio
@pytest.mark.integration
async def test_webhook_queue_defaults_both_slot_checks_on(async_client: AsyncClient, db_session, webhook_queue_setup):
    from backend.app.models.print_queue import PrintQueueItem

    api_key, printer, archive = webhook_queue_setup
    response = await async_client.post(
        "/api/v1/webhook/queue/add",
        headers={"X-API-Key": api_key},
        json={"printer_id": printer.id, "archive_id": archive.id},
    )

    assert response.status_code == 200, response.text
    item = await db_session.get(PrintQueueItem, response.json()["id"], populate_existing=True)
    assert item is not None
    assert json.loads(item.filament_overrides) == [
        {"slot_id": 1, "type": "PLA", "color": "#00FF00", "force_color_match": True, "force_series_match": True}
    ]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_webhook_queue_records_the_api_key_owner(async_client: AsyncClient, db_session, webhook_queue_setup):
    from sqlalchemy import update

    from backend.app.models.api_key import APIKey
    from backend.app.models.print_queue import PrintQueueItem
    from backend.app.models.user import User

    api_key, printer, archive = webhook_queue_setup
    owner = User(username="webhook-owner", password_hash="x")
    db_session.add(owner)
    await db_session.commit()
    await db_session.execute(update(APIKey).values(user_id=owner.id))
    await db_session.commit()

    response = await async_client.post(
        "/api/v1/webhook/queue/add",
        headers={"X-API-Key": api_key},
        json={"printer_id": printer.id, "archive_id": archive.id},
    )

    assert response.status_code == 200, response.text
    item = await db_session.get(PrintQueueItem, response.json()["id"], populate_existing=True)
    assert item.created_by_id == owner.id


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize(
    ("field", "value", "replacement"),
    [
        ("force_color_match", False, "force_series_match"),
        ("ams_mapping", [5], "pinned_tray_id"),
        ("required_filament_types", ["PLA"], "no longer accepted"),
    ],
)
async def test_webhook_queue_rejects_the_removed_job_level_fields(
    field, value, replacement, async_client: AsyncClient, webhook_queue_setup
):
    api_key, printer, archive = webhook_queue_setup
    response = await async_client.post(
        "/api/v1/webhook/queue/add",
        headers={"X-API-Key": api_key},
        json={"printer_id": printer.id, "archive_id": archive.id, field: value},
    )

    assert response.status_code == 422
    message = response.json()["detail"][0]["msg"]
    assert f"`{field}`" in message and replacement in message


@pytest.mark.asyncio
@pytest.mark.integration
async def test_webhook_queue_rejects_the_removed_color_name(async_client: AsyncClient, webhook_queue_setup):
    api_key, printer, archive = webhook_queue_setup
    response = await async_client.post(
        "/api/v1/webhook/queue/add",
        headers={"X-API-Key": api_key},
        json={
            "printer_id": printer.id,
            "archive_id": archive.id,
            "filament_overrides": [{"slot_id": 1, "type": "PLA", "color": "#00FF00", "color_name": "Green"}],
        },
    )

    assert response.status_code == 422
    assert "`color_name`" in response.json()["detail"][0]["msg"]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_webhook_queue_accepts_per_slot_opt_out(async_client: AsyncClient, db_session, webhook_queue_setup):
    from backend.app.models.print_queue import PrintQueueItem

    api_key, printer, archive = webhook_queue_setup
    response = await async_client.post(
        "/api/v1/webhook/queue/add",
        headers={"X-API-Key": api_key},
        json={
            "printer_id": printer.id,
            "archive_id": archive.id,
            "filament_overrides": [
                {
                    "slot_id": 1,
                    "type": "PLA",
                    "color": "#00FF00",
                    "force_color_match": False,
                    "force_series_match": False,
                }
            ],
        },
    )

    assert response.status_code == 200, response.text
    item = await db_session.get(PrintQueueItem, response.json()["id"], populate_existing=True)
    assert item is not None
    assert json.loads(item.filament_overrides) == [
        {"slot_id": 1, "type": "PLA", "color": "#00FF00", "force_color_match": False, "force_series_match": False}
    ]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_webhook_queue_rejects_cross_material_override(async_client: AsyncClient, webhook_queue_setup):
    api_key, printer, archive = webhook_queue_setup
    response = await async_client.post(
        "/api/v1/webhook/queue/add",
        headers={"X-API-Key": api_key},
        json={
            "printer_id": printer.id,
            "archive_id": archive.id,
            "filament_overrides": [{"slot_id": 1, "type": "ABS", "color": "#FFFFFF"}],
        },
    )

    assert response.status_code == 400
    assert "cannot change material family from PLA to ABS" in response.json()["detail"]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_webhook_queue_status_includes_dispatching(async_client: AsyncClient, db_session, webhook_queue_setup):
    """A sent-but-unacknowledged job remains visible as active queue work."""
    from backend.app.models.print_queue import PrintQueueItem

    api_key, printer, _archive = webhook_queue_setup
    db_session.add_all(
        [
            PrintQueueItem(printer_id=printer.id, position=1, status="pending"),
            PrintQueueItem(printer_id=printer.id, position=2, status="dispatching"),
            PrintQueueItem(printer_id=printer.id, position=3, status="printing"),
        ]
    )
    await db_session.commit()

    response = await async_client.get(
        f"/api/v1/webhook/queue?printer_id={printer.id}",
        headers={"X-API-Key": api_key},
    )

    assert response.status_code == 200, response.text
    queue = response.json()[0]
    assert queue["pending"] == 1
    assert queue["dispatching"] == 1
    assert queue["printing"] == 1
    assert [item["status"] for item in queue["items"]] == ["pending", "dispatching", "printing"]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_webhook_queue_add_wakes_the_scheduler(async_client: AsyncClient, webhook_queue_setup):
    """A webhook-added job starts a scheduler pass instead of waiting for the poll (#418)."""
    from unittest.mock import patch

    api_key, printer, archive = webhook_queue_setup
    with patch("backend.app.services.print_scheduler.scheduler.wake") as wake:
        response = await async_client.post(
            "/api/v1/webhook/queue/add",
            headers={"X-API-Key": api_key},
            json={"printer_id": printer.id, "archive_id": archive.id},
        )

    assert response.status_code == 200, response.text
    wake.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_webhook_queue_rejects_file_sliced_for_another_printer(
    async_client: AsyncClient, db_session, webhook_queue_setup
):
    from sqlalchemy import select

    from backend.app.models.print_queue import PrintQueueItem

    api_key, printer, archive = webhook_queue_setup
    archive.sliced_for_model = "A1"
    await db_session.commit()

    response = await async_client.post(
        "/api/v1/webhook/queue/add",
        headers={"X-API-Key": api_key},
        json={"archive_id": archive.id, "printer_id": printer.id},
    )

    assert response.status_code == 400
    assert "sliced for A1" in response.json()["detail"]
    assert (await db_session.execute(select(PrintQueueItem))).first() is None
