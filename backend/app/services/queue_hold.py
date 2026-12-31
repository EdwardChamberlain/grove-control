"""The queue-wide manual hold (#338): while it is on, no queued job is dispatched."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.db_dialect import upsert_setting
from backend.app.models.settings import Settings

QUEUE_HELD_KEY = "queue_held"


def _held_row():
    return select(Settings.id).where(Settings.key == QUEUE_HELD_KEY, Settings.value == "true")


def queue_not_held():
    """SQL condition for a claim on a queue item, so it cannot race the hold being set."""
    return ~_held_row().exists()


async def is_queue_held(db: AsyncSession) -> bool:
    return await db.scalar(select(_held_row().exists())) is True


async def set_queue_held(db: AsyncSession, held: bool) -> None:
    await upsert_setting(db, Settings, QUEUE_HELD_KEY, "true" if held else "false")
    await db.commit()
