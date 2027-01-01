"""The upgrade drops the queue's slicer nozzle pick (#526)."""

import importlib
import pkgutil

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from backend.app import models
from backend.app.core.database import Base, _migrate_drop_nozzle_pick_columns, _table_columns, run_migrations
from backend.app.schemas.print_queue import PrintQueueItemUpdate


async def test_drops_the_columns_once_and_keeps_the_rows(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'old.db'}")
    async with engine.begin() as conn:
        await conn.execute(
            text("CREATE TABLE print_queue (id INTEGER PRIMARY KEY, nozzle_mapping TEXT, nozzles_info TEXT)")
        )
        await conn.execute(text("CREATE TABLE print_queue_variants (id INTEGER PRIMARY KEY, nozzle_mapping TEXT)"))
        await conn.execute(text("INSERT INTO print_queue VALUES (1, '[0, 1]', NULL)"))

        await _migrate_drop_nozzle_pick_columns(conn)
        await _migrate_drop_nozzle_pick_columns(conn)

        assert await _table_columns(conn, "print_queue") == {"id"}
        assert await _table_columns(conn, "print_queue_variants") == {"id"}
        assert (await conn.execute(text("SELECT id FROM print_queue"))).all() == [(1,)]
    await engine.dispose()


async def test_the_upgrade_runs_it(tmp_path):
    for module in pkgutil.iter_modules(models.__path__):
        importlib.import_module(f"backend.app.models.{module.name}")
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'full.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        for table, column in (
            ("print_queue", "nozzle_mapping"),
            ("print_queue", "nozzles_info"),
            ("print_queue_variants", "nozzle_mapping"),
        ):
            await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} TEXT"))

        await run_migrations(conn)

        assert not {"nozzle_mapping", "nozzles_info"} & await _table_columns(conn, "print_queue")
        assert "nozzle_mapping" not in await _table_columns(conn, "print_queue_variants")
    await engine.dispose()


def test_a_request_that_still_sends_the_pick_is_rejected():
    with pytest.raises(ValidationError, match="nozzle_mapping"):
        PrintQueueItemUpdate.model_validate({"nozzle_mapping": [16, -1]})
