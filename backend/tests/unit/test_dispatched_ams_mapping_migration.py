"""``print_queue.dispatched_ams_mapping``: the tray mapping dispatch assigned, kept for usage attribution.

Added by the migration chain and, as a safety net, by ``ensure_queue_insert_schema``. Existing rows
get NULL, and running either twice changes nothing.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from backend.app.core import database as db_module
from backend.app.models.print_queue import PrintQueueItem


async def _columns(conn, table):
    return {row[1] for row in await conn.execute(text(f"PRAGMA table_info({table})"))}


@pytest.fixture
async def engine(tmp_path):
    eng = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'old.db'}")
    yield eng
    await eng.dispose()


def test_the_model_and_the_repair_list_agree_on_the_column():
    assert "dispatched_ams_mapping" in PrintQueueItem.__table__.columns
    assert PrintQueueItem.__table__.columns["dispatched_ams_mapping"].nullable
    assert db_module._QUEUE_INSERT_COLUMN_DEFINITIONS["dispatched_ams_mapping"] == ("TEXT", "TEXT")


@pytest.mark.asyncio
async def test_repair_adds_the_column_leaves_existing_rows_null_and_is_idempotent(engine):
    async with engine.begin() as conn:
        await conn.execute(
            text("CREATE TABLE print_queue (id INTEGER PRIMARY KEY, status VARCHAR(20), created_at DATETIME)")
        )
        await conn.execute(text("INSERT INTO print_queue (id, status) VALUES (1, 'printing')"))

        await db_module.ensure_queue_insert_schema(conn)
        await db_module.ensure_queue_insert_schema(conn)

        assert "dispatched_ams_mapping" in await _columns(conn, "print_queue")
        row = (await conn.execute(text("SELECT dispatched_ams_mapping FROM print_queue WHERE id = 1"))).one()
        assert row[0] is None


@pytest.mark.asyncio
async def test_the_migration_chain_adds_the_column_once_and_keeps_stored_values(engine):
    import importlib
    import pkgutil

    import backend.app.models as models
    from backend.app.core.database import Base

    for module in pkgutil.iter_modules(models.__path__):
        importlib.import_module(f"backend.app.models.{module.name}")

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(PrintQueueItem.__table__.insert().values(id=1, status="printing"))
        await conn.execute(text("ALTER TABLE print_queue DROP COLUMN dispatched_ams_mapping"))

        await db_module.run_migrations(conn)
        assert "dispatched_ams_mapping" in await _columns(conn, "print_queue")
        assert (await conn.execute(text("SELECT dispatched_ams_mapping FROM print_queue"))).scalar() is None

        await conn.execute(text("UPDATE print_queue SET dispatched_ams_mapping = '[2]' WHERE id = 1"))
        await db_module.run_migrations(conn)
        await db_module.ensure_queue_insert_schema(conn)
        assert (await conn.execute(text("SELECT dispatched_ams_mapping FROM print_queue"))).scalar() == "[2]"
