"""Migration of the job-level matching columns into per-slot settings (#446).

``print_queue.force_color_match``, ``ams_mapping`` and ``required_filament_types`` (and the variants'
``ams_mapping`` and ``required_filament_types``) are folded into ``filament_overrides`` for rows
that still have to be dispatched, then dropped.

The suite runs on SQLite. There is no PostgreSQL server in CI, so the PostgreSQL branch is covered by
capturing the SQL it would issue (the pattern of ``test_oidc_icon_migration_pg.py``): the data step is
shared SQL, the drop is ``DROP COLUMN IF EXISTS``.
"""

import json
import sqlite3
import zipfile
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import Session

from backend.app.core import database as db_module
from backend.app.core.config import settings
from backend.app.core.database import Base, _migrate_drop_legacy_match_columns
from backend.app.models.archive import PrintArchive
from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem


def _import_all_models():
    """Register every table, as ``init_db`` does, so a full ``run_migrations`` has all it alters."""
    import importlib
    import pkgutil

    import backend.app.models as models

    for module in pkgutil.iter_modules(models.__path__):
        importlib.import_module(f"backend.app.models.{module.name}")


LEGACY_QUEUE = {"force_color_match", "ams_mapping", "required_filament_types"}
LEGACY_VARIANT = {"ams_mapping", "required_filament_types"}


def _write_3mf(path, filaments='<filament id="1" type="PLA" color="#FF0000" used_g="5"/>'):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "Metadata/slice_info.config",
            f'<config><plate><metadata key="index" value="1"/>{filaments}</plate></config>',
        )


@pytest.fixture
def base_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "base_dir", tmp_path)
    return tmp_path


@pytest.fixture
async def engine(tmp_path):
    _import_all_models()

    eng = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'legacy.db'}")
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # A database as it was before the columns were dropped.
        await conn.execute(text("ALTER TABLE print_queue ADD COLUMN force_color_match BOOLEAN DEFAULT 1"))
        await conn.execute(text("ALTER TABLE print_queue ADD COLUMN ams_mapping TEXT"))
        await conn.execute(text("ALTER TABLE print_queue ADD COLUMN required_filament_types TEXT"))
        await conn.execute(text("ALTER TABLE print_queue_variants ADD COLUMN ams_mapping TEXT"))
        await conn.execute(text("ALTER TABLE print_queue_variants ADD COLUMN required_filament_types TEXT"))
    yield eng
    await eng.dispose()


async def _columns(conn, table):
    return {row[1] for row in await conn.execute(text(f"PRAGMA table_info({table})"))}


async def _add_item(
    conn,
    item_id,
    *,
    status="pending",
    job_colour=1,
    overrides=None,
    mapping=None,
    archive_id=None,
    library_file_id=None,
    plate_id=None,
):
    """Insert a queue row through the model, then set the legacy columns the model no longer has."""

    def insert(sync_conn):
        with Session(bind=sync_conn) as session:
            session.add(
                PrintQueueItem(
                    id=item_id,
                    status=status,
                    position=0,
                    archive_id=archive_id,
                    library_file_id=library_file_id,
                    plate_id=plate_id,
                    filament_overrides=json.dumps(overrides) if overrides is not None else None,
                )
            )
            session.flush()

    await conn.run_sync(insert)
    await conn.execute(
        text(
            "UPDATE print_queue SET force_color_match = :colour, ams_mapping = :mapping, "
            "required_filament_types = '[\"PLA\"]' WHERE id = :id"
        ),
        {"id": item_id, "colour": job_colour, "mapping": json.dumps(mapping) if mapping is not None else None},
    )


async def _add_library_file(conn, file_id=1):
    def insert(sync_conn):
        with Session(bind=sync_conn) as session:
            session.add(
                LibraryFile(
                    id=file_id, filename="lib.3mf", file_path="lib.3mf", file_type="3mf", file_size=1, is_external=False
                )
            )
            session.flush()

    await conn.run_sync(insert)


async def _overrides(conn, item_id, table="print_queue"):
    raw = (await conn.execute(text(f"SELECT filament_overrides FROM {table} WHERE id = :id"), {"id": item_id})).scalar()
    return json.loads(raw) if raw else None


async def _add_archive(conn, archive_id, file_path):
    def insert(sync_conn):
        with Session(bind=sync_conn) as session:
            session.add(
                PrintArchive(id=archive_id, filename="a.3mf", file_path=str(file_path), file_size=1, status="completed")
            )
            session.flush()

    await conn.run_sync(insert)


def _slot(slot_id, **extra):
    return {"slot_id": slot_id, "type": "PLA", "color": "#FF0000", **extra}


class TestSlotsWithOverrides:
    @pytest.mark.asyncio
    async def test_flags_take_the_slot_own_value_else_the_job_flag(self, engine):
        async with engine.begin() as conn:
            await _add_item(
                conn,
                1,
                job_colour=0,
                overrides=[
                    _slot(1),  # nothing set: both follow the job flag (off)
                    _slot(2, force_color_match=True),  # colour on: finish follows it
                    _slot(3, force_color_match=False, force_finish_match=True),  # explicit finish kept
                    _slot(4, force_finish_match=False),  # colour from the job flag, finish kept
                ],
            )
            await _add_item(conn, 2, job_colour=1, overrides=[_slot(1), _slot(2, force_color_match=False)])
            await _migrate_drop_legacy_match_columns(conn)

            flags = {
                row["slot_id"]: (row["force_color_match"], row["force_finish_match"])
                for row in await _overrides(conn, 1)
            }
            assert flags == {1: (False, False), 2: (True, True), 3: (False, True), 4: (False, False)}
            flags = {
                row["slot_id"]: (row["force_color_match"], row["force_finish_match"])
                for row in await _overrides(conn, 2)
            }
            assert flags == {1: (True, True), 2: (False, False)}

    @pytest.mark.asyncio
    async def test_other_slot_fields_are_preserved(self, engine):
        async with engine.begin() as conn:
            await _add_item(conn, 1, job_colour=1, overrides=[_slot(1, color_name="Red", pinned_tray_id=3)])
            await _migrate_drop_legacy_match_columns(conn)
            (slot,) = await _overrides(conn, 1)
            assert slot["color_name"] == "Red"
            assert slot["pinned_tray_id"] == 3
            assert slot["color"] == "#FF0000"

    @pytest.mark.asyncio
    async def test_a_non_boolean_flag_counts_as_missing(self, engine):
        async with engine.begin() as conn:
            await _add_item(conn, 1, job_colour=0, overrides=[_slot(1, force_color_match="yes", force_finish_match=1)])
            await _migrate_drop_legacy_match_columns(conn)
            (slot,) = await _overrides(conn, 1)
            assert (slot["force_color_match"], slot["force_finish_match"]) == (False, False)

    @pytest.mark.asyncio
    async def test_unparseable_overrides_leave_the_row(self, engine):
        async with engine.begin() as conn:
            await _add_item(conn, 1, job_colour=0)
            await conn.execute(text("UPDATE print_queue SET filament_overrides = '{not json'"))
            await _migrate_drop_legacy_match_columns(conn)
            raw = (await conn.execute(text("SELECT filament_overrides FROM print_queue"))).scalar()
            assert raw == "{not json"


class TestSlotsWithoutOverrides:
    @pytest.mark.asyncio
    async def test_job_colour_on_writes_nothing(self, engine, base_dir):
        _write_3mf(base_dir / "a.3mf")
        async with engine.begin() as conn:
            await _add_archive(conn, 1, "a.3mf")
            await _add_item(conn, 1, job_colour=1, archive_id=1)
            await _migrate_drop_legacy_match_columns(conn)
            assert await _overrides(conn, 1) is None

    @pytest.mark.asyncio
    async def test_job_colour_off_builds_slots_from_an_archive_file(self, engine, base_dir):
        _write_3mf(
            base_dir / "a.3mf",
            '<filament id="1" type="PLA" color="#FF0000" used_g="5"/><filament id="2" type="PETG" color="#00FF00" used_g="3"/>',
        )
        async with engine.begin() as conn:
            await _add_archive(conn, 1, "a.3mf")
            await _add_item(conn, 1, job_colour=0, archive_id=1, plate_id=1)
            await _migrate_drop_legacy_match_columns(conn)
            slots = await _overrides(conn, 1)
            assert [(s["slot_id"], s["type"], s["color"]) for s in slots] == [
                (1, "PLA", "#FF0000"),
                (2, "PETG", "#00FF00"),
            ]
            assert all(not s["force_color_match"] and not s["force_finish_match"] for s in slots)

    @pytest.mark.asyncio
    async def test_job_colour_off_builds_slots_from_a_library_file(self, engine, base_dir):
        _write_3mf(base_dir / "lib.3mf")
        async with engine.begin() as conn:
            await _add_library_file(conn)
            await _add_item(conn, 1, job_colour=0, library_file_id=1)
            await _migrate_drop_legacy_match_columns(conn)
            (slot,) = await _overrides(conn, 1)
            assert slot["force_color_match"] is False and slot["force_finish_match"] is False

    @pytest.mark.asyncio
    async def test_job_colour_off_with_an_unreadable_file_leaves_the_row(self, engine, base_dir):
        async with engine.begin() as conn:
            await _add_archive(conn, 1, "missing.3mf")
            await _add_item(conn, 1, job_colour=0, archive_id=1)
            await _add_item(conn, 2, job_colour=0)  # no source at all
            await _migrate_drop_legacy_match_columns(conn)
            assert await _overrides(conn, 1) is None
            assert await _overrides(conn, 2) is None
            assert "force_color_match" not in await _columns(conn, "print_queue")


class TestSparseOverrides:
    @pytest.mark.asyncio
    async def test_colour_off_job_keeps_its_opt_out_and_pins_on_the_slots_the_overrides_leave_out(
        self, engine, base_dir
    ):
        _write_3mf(
            base_dir / "a.3mf",
            '<filament id="1" type="PLA" color="#FF0000" used_g="5"/>'
            '<filament id="2" type="PETG" color="#00FF00" used_g="3"/>'
            '<filament id="3" type="ABS" color="#0000FF" used_g="2"/>',
        )
        async with engine.begin() as conn:
            await _add_archive(conn, 1, "a.3mf")
            await _add_item(conn, 1, job_colour=0, archive_id=1, plate_id=1, overrides=[_slot(1)], mapping=[5, 6, 7])
            await _migrate_drop_legacy_match_columns(conn)
            slots = {s["slot_id"]: s for s in await _overrides(conn, 1)}
            assert sorted(slots) == [1, 2, 3]
            assert {i: (s["force_color_match"], s["force_finish_match"]) for i, s in slots.items()} == {
                1: (False, False),
                2: (False, False),
                3: (False, False),
            }
            assert {i: s["pinned_tray_id"] for i, s in slots.items()} == {1: 5, 2: 6, 3: 7}
            assert slots[2]["type"] == "PETG"

    @pytest.mark.asyncio
    async def test_colour_on_job_adds_nothing(self, engine, base_dir):
        _write_3mf(
            base_dir / "a.3mf",
            '<filament id="1" type="PLA" color="#FF0000" used_g="5"/><filament id="2" type="PETG" color="#00FF00" used_g="3"/>',
        )
        async with engine.begin() as conn:
            await _add_archive(conn, 1, "a.3mf")
            await _add_item(conn, 1, job_colour=1, archive_id=1, overrides=[_slot(1)])
            await _migrate_drop_legacy_match_columns(conn)
            assert [s["slot_id"] for s in await _overrides(conn, 1)] == [1]


class TestStoredMapping:
    @pytest.mark.asyncio
    async def test_only_slots_with_both_checks_off_become_pins(self, engine):
        async with engine.begin() as conn:
            await _add_item(
                conn,
                1,
                job_colour=1,
                # Position slot_id - 1; -1 and null mean unassigned.
                mapping=[5, 6, -1, None, 9],
                overrides=[
                    _slot(1, force_color_match=False, force_finish_match=False),  # pin to 5
                    _slot(2, force_color_match=True, force_finish_match=False),  # colour on: no pin
                    _slot(3, force_color_match=False, force_finish_match=False),  # -1: no pin
                    _slot(4, force_color_match=False, force_finish_match=False),  # null: no pin
                    _slot(5, force_color_match=False, force_finish_match=False),  # pin to 9
                    _slot(6, force_color_match=False, force_finish_match=False),  # beyond the list
                ],
            )
            await _migrate_drop_legacy_match_columns(conn)
            pins = {s["slot_id"]: s.get("pinned_tray_id") for s in await _overrides(conn, 1)}
            assert pins == {1: 5, 2: None, 3: None, 4: None, 5: 9, 6: None}

    @pytest.mark.asyncio
    async def test_an_existing_pin_wins_and_the_slot_flags_come_from_the_job(self, engine):
        async with engine.begin() as conn:
            await _add_item(
                conn,
                1,
                job_colour=0,
                mapping=[5, 6],
                overrides=[_slot(1, pinned_tray_id=2), _slot(2)],
            )
            await _migrate_drop_legacy_match_columns(conn)
            pins = {s["slot_id"]: s.get("pinned_tray_id") for s in await _overrides(conn, 1)}
            assert pins == {1: 2, 2: 6}

    @pytest.mark.asyncio
    async def test_pins_for_slots_built_from_the_file(self, engine, base_dir):
        _write_3mf(base_dir / "a.3mf")
        async with engine.begin() as conn:
            await _add_archive(conn, 1, "a.3mf")
            await _add_item(conn, 1, job_colour=0, archive_id=1, mapping=[4])
            await _migrate_drop_legacy_match_columns(conn)
            (slot,) = await _overrides(conn, 1)
            assert slot["pinned_tray_id"] == 4

    @pytest.mark.asyncio
    async def test_a_malformed_mapping_is_discarded(self, engine):
        async with engine.begin() as conn:
            await _add_item(conn, 1, job_colour=0, overrides=[_slot(1)])
            await conn.execute(text("UPDATE print_queue SET ams_mapping = 'nope'"))
            await _migrate_drop_legacy_match_columns(conn)
            (slot,) = await _overrides(conn, 1)
            assert "pinned_tray_id" not in slot


class TestWhichRowsAreMigrated:
    @pytest.mark.asyncio
    async def test_only_open_rows_are_converted_and_every_row_loses_the_columns(self, engine):
        async with engine.begin() as conn:
            for item_id, status in enumerate(["pending", "preheating", "printing", "completed", "failed"], start=1):
                await _add_item(conn, item_id, status=status, job_colour=0, overrides=[_slot(1)])
            await _migrate_drop_legacy_match_columns(conn)
            converted = {i: (await _overrides(conn, i))[0].get("force_color_match") for i in range(1, 6)}
            assert converted == {1: False, 2: False, 3: None, 4: None, 5: None}
            assert not LEGACY_QUEUE & await _columns(conn, "print_queue")
            assert not LEGACY_VARIANT & await _columns(conn, "print_queue_variants")

    @pytest.mark.asyncio
    async def test_skipped_and_dispatching_rows_come_back_correct(self, engine, base_dir):
        # Both return to ``pending`` (resume after a failed print; a released dispatch reservation).
        _write_3mf(base_dir / "a.3mf")
        async with engine.begin() as conn:
            await _add_archive(conn, 1, "a.3mf")
            await _add_item(conn, 1, status="skipped", job_colour=0, archive_id=1, mapping=[4])
            await _add_item(conn, 2, status="dispatching", job_colour=0, archive_id=1, mapping=[9])
            await _migrate_drop_legacy_match_columns(conn)
            for item_id, tray in ((1, 4), (2, 9)):
                (slot,) = await _overrides(conn, item_id)
                assert (slot["force_color_match"], slot["force_finish_match"]) == (False, False)
                assert slot["pinned_tray_id"] == tray

    @pytest.mark.asyncio
    async def test_variants_of_open_items_follow_their_item(self, engine, base_dir):
        _write_3mf(base_dir / "lib.3mf")
        async with engine.begin() as conn:
            await _add_library_file(conn)
            await _add_item(conn, 1, job_colour=0)
            await _add_item(conn, 2, status="completed", job_colour=0)
            for variant_id, item_id, overrides, mapping in [
                (1, 1, [_slot(1)], [7]),  # with slots: flags from the item, pin from the mapping
                (2, 1, None, None),  # without: built from its file, flags off
                (3, 2, [_slot(1)], [7]),  # item no longer open: untouched
            ]:
                await conn.execute(
                    text(
                        "INSERT INTO print_queue_variants (id, queue_item_id, position, library_file_id, target_model, "
                        "filament_overrides, ams_mapping) VALUES (:id, :item, 0, 1, 'X1C', :o, :m)"
                    ),
                    {
                        "id": variant_id,
                        "item": item_id,
                        "o": json.dumps(overrides) if overrides else None,
                        "m": json.dumps(mapping) if mapping else None,
                    },
                )
            await _migrate_drop_legacy_match_columns(conn)

            (first,) = await _overrides(conn, 1, "print_queue_variants")
            assert (first["force_color_match"], first["force_finish_match"], first["pinned_tray_id"]) == (
                False,
                False,
                7,
            )
            (second,) = await _overrides(conn, 2, "print_queue_variants")
            assert second["force_color_match"] is False
            (third,) = await _overrides(conn, 3, "print_queue_variants")
            assert "force_color_match" not in third


class TestDropAndFailureBehaviour:
    @pytest.mark.asyncio
    async def test_runs_twice_without_changing_anything(self, engine):
        async with engine.begin() as conn:
            await _add_item(conn, 1, job_colour=0, mapping=[5], overrides=[_slot(1)])
            await _migrate_drop_legacy_match_columns(conn)
            first = await _overrides(conn, 1)
            await _migrate_drop_legacy_match_columns(conn)
            assert await _overrides(conn, 1) == first

    @pytest.mark.asyncio
    async def test_the_sqlite_triggers_do_not_block_the_drop(self, engine):
        async with engine.begin() as conn:
            await db_module._ensure_sqlite_archive_queue_integrity(conn)
            triggers = (await conn.execute(text("SELECT count(*) FROM sqlite_master WHERE type='trigger'"))).scalar()
            assert triggers
            await _migrate_drop_legacy_match_columns(conn)
            assert not LEGACY_QUEUE & await _columns(conn, "print_queue")

    @pytest.mark.asyncio
    async def test_a_failure_in_the_data_step_rolls_everything_back_and_drops_nothing(self, engine):
        async with engine.begin() as conn:
            await _add_item(conn, 1, job_colour=0, overrides=[_slot(1)])
            await _add_item(conn, 2, job_colour=0, overrides=[_slot(1)])
            original = db_module._convert_legacy_match_settings
            calls = 0

            async def fail_on_second(*args):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise RuntimeError("boom")
                return await original(*args)

            with (
                patch.object(db_module, "_convert_legacy_match_settings", fail_on_second),
                pytest.raises(RuntimeError, match="boom"),
            ):
                await _migrate_drop_legacy_match_columns(conn)

            assert await _columns(conn, "print_queue") >= LEGACY_QUEUE
            assert await _columns(conn, "print_queue_variants") >= LEGACY_VARIANT
            assert "force_color_match" not in (await _overrides(conn, 1))[0]  # the first row's write was undone

    @pytest.mark.asyncio
    async def test_old_sqlite_keeps_the_columns_and_still_migrates_the_data(self, engine, caplog, monkeypatch):
        monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 34, 1))
        async with engine.begin() as conn:
            await _add_item(conn, 1, job_colour=0, mapping=[5], overrides=[_slot(1)])
            with caplog.at_level("WARNING"):
                await _migrate_drop_legacy_match_columns(conn)
            assert "cannot drop columns" in caplog.text
            assert await _columns(conn, "print_queue") >= LEGACY_QUEUE
            (slot,) = await _overrides(conn, 1)
            assert slot["force_color_match"] is False and slot["pinned_tray_id"] == 5
            # The stored mapping is cleared, so a later run cannot pin it again after the user unpins.
            assert (await conn.execute(text("SELECT ams_mapping FROM print_queue"))).scalar() is None

    @pytest.mark.asyncio
    async def test_a_column_sqlite_refuses_to_drop_is_left_in_place(self, engine, caplog):
        async with engine.begin() as conn:
            await conn.execute(text("CREATE INDEX ix_legacy_required ON print_queue (required_filament_types)"))
            with caplog.at_level("WARNING"):
                await _migrate_drop_legacy_match_columns(conn)
            assert "Could not drop print_queue.required_filament_types" in caplog.text
            columns = await _columns(conn, "print_queue")
            assert "required_filament_types" in columns
            assert not {"force_color_match", "ams_mapping"} & columns

    @pytest.mark.asyncio
    async def test_nothing_to_do_on_a_current_schema(self, tmp_path):
        _import_all_models()
        eng = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'current.db'}")
        try:
            async with eng.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
                await _migrate_drop_legacy_match_columns(conn)
                assert not LEGACY_QUEUE & await _columns(conn, "print_queue")
        finally:
            await eng.dispose()


class TestStartupDoesNotReAddTheColumns:
    @pytest.mark.asyncio
    async def test_full_migration_run_drops_them_and_a_second_run_keeps_them_gone(self, engine):
        async with engine.begin() as conn:
            await _add_item(conn, 1, job_colour=0, overrides=[_slot(1)])
            await db_module.run_migrations(conn)
            await db_module.ensure_queue_insert_schema(conn)
            assert not LEGACY_QUEUE & await _columns(conn, "print_queue")
            assert not LEGACY_VARIANT & await _columns(conn, "print_queue_variants")
            assert (await _overrides(conn, 1))[0]["force_color_match"] is False

        async with engine.begin() as conn:
            await db_module.run_migrations(conn)
            await db_module.ensure_queue_insert_schema(conn)
            assert not LEGACY_QUEUE & await _columns(conn, "print_queue")

    @pytest.mark.asyncio
    async def test_a_fresh_database_never_gets_them(self, tmp_path):
        _import_all_models()
        eng = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'fresh.db'}")
        try:
            async with eng.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
                await db_module.run_migrations(conn)
                await db_module.ensure_queue_insert_schema(conn)
                assert not LEGACY_QUEUE & await _columns(conn, "print_queue")
        finally:
            await eng.dispose()


class _AsyncCtxStub:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False


class TestPostgresStatements:
    """No PostgreSQL server in CI: check the SQL the PostgreSQL branch issues."""

    def _conn(self):
        conn = MagicMock()
        conn.dialect.name = "postgresql"
        conn.begin_nested = lambda: _AsyncCtxStub()
        conn.execute = AsyncMock()
        return conn

    @pytest.mark.asyncio
    async def test_drops_each_column_with_if_exists_after_the_data_step(self):
        conn = self._conn()
        order = []
        conn.execute.side_effect = lambda statement, *a, **k: order.append(("sql", str(statement)))

        async def data_step(_conn, columns):
            order.append(("data", columns))

        async def columns(_conn, table):
            return {"print_queue": LEGACY_QUEUE | {"id"}, "print_queue_variants": LEGACY_VARIANT | {"id"}}[table]

        with (
            patch.object(db_module, "_table_columns", columns),
            patch.object(db_module, "_migrate_legacy_match_data", data_step),
        ):
            await _migrate_drop_legacy_match_columns(conn)

        assert order[0][0] == "data"
        assert order[0][1] == {"print_queue": LEGACY_QUEUE, "print_queue_variants": LEGACY_VARIANT}
        assert [sql for kind, sql in order[1:]] == [
            "ALTER TABLE print_queue DROP COLUMN IF EXISTS ams_mapping",
            "ALTER TABLE print_queue DROP COLUMN IF EXISTS force_color_match",
            "ALTER TABLE print_queue DROP COLUMN IF EXISTS required_filament_types",
            "ALTER TABLE print_queue_variants DROP COLUMN IF EXISTS ams_mapping",
            "ALTER TABLE print_queue_variants DROP COLUMN IF EXISTS required_filament_types",
        ]

    @pytest.mark.asyncio
    async def test_a_failed_drop_is_not_swallowed(self):
        from sqlalchemy.exc import OperationalError

        conn = self._conn()
        conn.execute.side_effect = OperationalError("ALTER TABLE", {}, RuntimeError("permission denied"))

        async def columns(_conn, table):
            return {"force_color_match"} if table == "print_queue" else set()

        with (
            patch.object(db_module, "_table_columns", columns),
            patch.object(db_module, "_migrate_legacy_match_data", AsyncMock()),
            pytest.raises(OperationalError),
        ):
            await _migrate_drop_legacy_match_columns(conn)


class TestCrossDatabaseRestore:
    @pytest.mark.asyncio
    async def test_a_backup_file_is_converted_before_its_rows_are_imported(self, engine, tmp_path):
        """``_import_sqlite_to_postgres`` converts the source file first; the legacy columns are not imported."""
        from backend.app.core.database import convert_legacy_match_settings_in_sqlite_file

        files = tmp_path / "extracted"
        files.mkdir()
        _write_3mf(files / "a.3mf")
        async with engine.begin() as conn:
            await _add_archive(conn, 1, "a.3mf")
            await _add_item(conn, 1, job_colour=0, archive_id=1, mapping=[4])
            await _add_item(conn, 2, job_colour=1, overrides=[_slot(1)])
        await engine.dispose()

        await convert_legacy_match_settings_in_sqlite_file(tmp_path / "legacy.db", files)

        src = sqlite3.connect(tmp_path / "legacy.db")
        try:
            converted = json.loads(src.execute("SELECT filament_overrides FROM print_queue WHERE id = 1").fetchone()[0])
            assert converted[0]["pinned_tray_id"] == 4
            assert (converted[0]["force_color_match"], converted[0]["force_finish_match"]) == (False, False)
        finally:
            src.close()

    @pytest.mark.asyncio
    async def test_library_jobs_and_variants_are_read_from_the_data_directory(self, engine, base_dir, tmp_path, caplog):
        """The backup zip has no library directory: those files come from the data directory."""
        from backend.app.core.database import convert_legacy_match_settings_in_sqlite_file

        files = tmp_path / "extracted"
        files.mkdir()  # no library/ here
        _write_3mf(base_dir / "lib.3mf")
        async with engine.begin() as conn:
            await _add_library_file(conn)
            await _add_item(conn, 1, job_colour=0, library_file_id=1, mapping=[5])
            await _add_item(conn, 2, job_colour=0)  # carries the variant
            await conn.execute(
                text(
                    "INSERT INTO print_queue_variants (id, queue_item_id, position, library_file_id, target_model, "
                    "ams_mapping) VALUES (1, 2, 0, 1, 'X1C', '[6]')"
                )
            )
            await _add_item(conn, 3, job_colour=0, library_file_id=99)  # file gone
        await engine.dispose()

        with caplog.at_level("WARNING"):
            await convert_legacy_match_settings_in_sqlite_file(tmp_path / "legacy.db", files)

        src = sqlite3.connect(tmp_path / "legacy.db")
        try:
            job = json.loads(src.execute("SELECT filament_overrides FROM print_queue WHERE id = 1").fetchone()[0])
            variant = json.loads(
                src.execute("SELECT filament_overrides FROM print_queue_variants WHERE id = 1").fetchone()[0]
            )
            assert job[0]["pinned_tray_id"] == 5 and job[0]["force_color_match"] is False
            assert variant[0]["pinned_tray_id"] == 6 and variant[0]["force_finish_match"] is False
            assert src.execute("SELECT filament_overrides FROM print_queue WHERE id = 3").fetchone()[0] is None
        finally:
            src.close()
        assert "queue item 3 not converted" in caplog.text

    @pytest.mark.asyncio
    async def test_a_file_without_the_legacy_columns_is_left_alone(self, tmp_path):
        from backend.app.core.database import convert_legacy_match_settings_in_sqlite_file

        path = tmp_path / "current.db"
        src = sqlite3.connect(path)
        src.execute("CREATE TABLE print_queue (id INTEGER PRIMARY KEY, filament_overrides TEXT)")
        src.commit()
        src.close()
        await convert_legacy_match_settings_in_sqlite_file(path)

    @pytest.mark.asyncio
    async def test_the_import_runs_the_conversion_first(self, tmp_path):
        from backend.app.api.routes import settings as settings_module

        calls = []

        async def fake_convert(path, files_root=None):
            calls.append((path, files_root))
            raise RuntimeError("stop after the conversion")

        with (
            patch("backend.app.core.database.convert_legacy_match_settings_in_sqlite_file", fake_convert),
            pytest.raises(RuntimeError, match="stop after"),
        ):
            await settings_module._import_sqlite_to_postgres(tmp_path / "b.db", "postgresql+asyncpg://x/x", tmp_path)
        assert calls == [(tmp_path / "b.db", tmp_path)]
