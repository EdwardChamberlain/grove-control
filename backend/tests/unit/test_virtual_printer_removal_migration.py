"""The upgrade that removes the virtual printer (#512) archives pending uploads, then drops its data."""

import shutil
import sqlite3
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.app.core import database
from backend.app.core.config import settings
from backend.app.models.archive import PrintArchive
from backend.app.models.project import Project
from backend.app.services.archive import ArchiveService
from backend.app.services.virtual_printer_removal import (
    copy_pending_uploads,
    export_pending_uploads,
    remove_virtual_printer_data,
)


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "base_dir", tmp_path)
    monkeypatch.setattr(settings, "archive_dir", tmp_path / "archive")
    uploads = tmp_path / "virtual_printer" / "uploads" / "1"
    uploads.mkdir(parents=True)
    (tmp_path / "virtual_printer" / "certs").mkdir()
    (tmp_path / "virtual_printer" / "certs" / "ca.pem").write_text("cert")
    return tmp_path


def _make_3mf(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("3D/3dmodel.model", '<model><metadata name="Title">Embedded title</metadata></model>')
    return path


async def _legacy_tables(db):
    await db.execute(text("CREATE TABLE virtual_printers (id INTEGER PRIMARY KEY, name VARCHAR(100))"))
    await db.execute(
        text(
            "CREATE TABLE pending_uploads (id INTEGER PRIMARY KEY, filename VARCHAR(255), file_path VARCHAR(500),"
            " status VARCHAR(20), tags TEXT, notes TEXT, project_id INTEGER)"
        )
    )
    await db.commit()


async def _pending(db, path, status="pending", **values):
    await db.execute(
        text(
            "INSERT INTO pending_uploads (filename, file_path, status, tags, notes, project_id)"
            " VALUES (:filename, :file_path, :status, :tags, :notes, :project_id)"
        ),
        {"filename": Path(path).name, "file_path": str(path), "status": status}
        | {"tags": None, "notes": None, "project_id": None}
        | values,
    )
    await db.commit()


async def _setting(db, key, value):
    await db.execute(text("INSERT INTO settings (key, value) VALUES (:k, :v)"), {"k": key, "v": value})
    await db.commit()


async def _tables(db):
    connection = await db.connection()
    return set(await connection.run_sync(lambda conn: inspect(conn).get_table_names()))


async def _setting_keys(db):
    return set((await db.execute(text("SELECT key FROM settings"))).scalars())


async def _archives(db):
    return list((await db.execute(select(PrintArchive))).scalars())


async def test_archives_pending_uploads_then_removes_tables_settings_and_folder(db_session, data_dir):
    project = Project(name="Brackets")
    db_session.add(project)
    await db_session.commit()
    project_id = project.id
    await _legacy_tables(db_session)
    upload = _make_3mf(data_dir / "virtual_printer" / "uploads" / "1" / "bracket.3mf")
    await _pending(db_session, upload, tags="a,b", notes="keep me", project_id=project_id)
    await _pending(db_session, data_dir / "virtual_printer" / "uploads" / "1" / "old.3mf", status="discarded")
    await _setting(db_session, "virtual_printer_access_code", "12345678")
    await _setting(db_session, "virtual_printer_archive_name_source", "filename")
    await _setting(db_session, "virtualXprinterXunrelated", "stays")

    await remove_virtual_printer_data(db_session)

    [archive] = await _archives(db_session)
    assert archive.status == "archived"
    assert archive.print_name == "bracket"  # the "filename" name source is honoured
    assert (archive.tags, archive.notes, archive.project_id) == ("a,b", "keep me", project_id)
    assert (data_dir / archive.file_path).is_file()
    assert not await _tables(db_session) & {"virtual_printers", "pending_uploads"}
    assert await _setting_keys(db_session) == {"virtualXprinterXunrelated"}
    assert not (data_dir / "virtual_printer").exists()


async def test_finds_uploads_after_the_data_directory_moved(db_session, data_dir):
    await _legacy_tables(db_session)
    _make_3mf(data_dir / "virtual_printer" / "uploads" / "1" / "moved.3mf")
    await _pending(db_session, "/old/host/virtual_printer/uploads/1/moved.3mf")

    await remove_virtual_printer_data(db_session)

    [archive] = await _archives(db_session)
    assert archive.print_name == "Embedded title"


async def test_upload_is_kept_while_the_uploads_folder_is_missing(db_session, data_dir):
    await _legacy_tables(db_session)
    upload = data_dir / "virtual_printer" / "uploads" / "2" / "unmounted.3mf"
    shutil.rmtree(data_dir / "virtual_printer" / "uploads")  # as when a volume is not mounted
    await _pending(db_session, upload, notes="keep me")

    await remove_virtual_printer_data(db_session)

    assert await _archives(db_session) == []
    assert "pending_uploads" in await _tables(db_session)

    upload.parent.mkdir(parents=True)
    _make_3mf(upload)
    await remove_virtual_printer_data(db_session)

    assert [a.notes for a in await _archives(db_session)] == ["keep me"]
    assert "pending_uploads" not in await _tables(db_session)


async def test_upload_deleted_from_its_folder_is_dropped(db_session, data_dir, caplog):
    await _legacy_tables(db_session)
    upload = data_dir / "virtual_printer" / "uploads" / "1" / "deleted.3mf"
    await _pending(db_session, upload, notes="already handled")

    await remove_virtual_printer_data(db_session)

    assert await _archives(db_session) == []
    assert "pending_uploads" not in await _tables(db_session)
    assert not (data_dir / "virtual_printer").exists()
    assert "already handled" in caplog.text


async def test_upload_of_a_deleted_virtual_printer_is_dropped(db_session, data_dir):
    await _legacy_tables(db_session)
    # Deleting a virtual printer removed its folder under uploads/ and left the row.
    await _pending(db_session, data_dir / "virtual_printer" / "uploads" / "9" / "gone.3mf")

    await remove_virtual_printer_data(db_session)

    assert "pending_uploads" not in await _tables(db_session)
    assert not (data_dir / "virtual_printer").exists()


@pytest.mark.parametrize("failure", [OSError("disk full"), None])
async def test_failed_archive_keeps_the_upload_and_retries(db_session, data_dir, monkeypatch, failure):
    await _legacy_tables(db_session)
    upload = _make_3mf(data_dir / "virtual_printer" / "uploads" / "1" / "keep.3mf")
    await _pending(db_session, upload)
    await _setting(db_session, "virtual_printer_access_code", "12345678")
    await _setting(db_session, "virtual_printer_archive_name_source", "filename")

    async def broken(self, **kwargs):
        if failure:
            raise failure

    with monkeypatch.context() as patched:
        patched.setattr(ArchiveService, "archive_print", broken)
        await remove_virtual_printer_data(db_session)

    assert upload.is_file()
    assert "pending_uploads" in await _tables(db_session)
    assert "virtual_printers" not in await _tables(db_session)
    assert await _setting_keys(db_session) == {"virtual_printer_archive_name_source"}

    await remove_virtual_printer_data(db_session)

    assert [a.print_name for a in await _archives(db_session)] == ["keep"]
    assert "pending_uploads" not in await _tables(db_session)
    assert await _setting_keys(db_session) == set()


async def test_does_nothing_on_an_install_without_the_tables(db_session, data_dir):
    await remove_virtual_printer_data(db_session)

    assert (data_dir / "virtual_printer" / "certs" / "ca.pem").exists()


async def test_copies_pending_uploads_from_an_older_sqlite_backup(db_session, tmp_path):
    source = sqlite3.connect(tmp_path / "backup.db")
    source.execute(
        "CREATE TABLE pending_uploads (id INTEGER PRIMARY KEY, filename TEXT, file_path TEXT, status TEXT,"
        " source_ip TEXT)"
    )
    source.execute("INSERT INTO pending_uploads VALUES (1, 'a.3mf', '/x/a.3mf', 'pending', '1.2.3.4')")
    source.execute("INSERT INTO pending_uploads VALUES (2, 'b.3mf', '/x/b.3mf', 'archived', '1.2.3.4')")

    await copy_pending_uploads(source, await db_session.connection())

    rows = (await db_session.execute(text("SELECT filename, status FROM pending_uploads"))).all()
    assert [tuple(row) for row in rows] == [("a.3mf", "pending")]
    source.close()


async def test_copy_skips_a_backup_without_pending_uploads(db_session, tmp_path):
    source = sqlite3.connect(tmp_path / "backup.db")

    await copy_pending_uploads(source, await db_session.connection())

    assert "pending_uploads" not in await _tables(db_session)
    source.close()


async def test_same_named_uploads_each_keep_their_own_file(db_session, data_dir):
    await _legacy_tables(db_session)
    contents = []
    for printer in ("1", "2"):
        folder = data_dir / "virtual_printer" / "uploads" / printer
        folder.mkdir(exist_ok=True)
        with zipfile.ZipFile(folder / "Benchy.3mf", "w") as zf:
            zf.writestr("printer.txt", printer)
        contents.append((folder / "Benchy.3mf").read_bytes())
        await _pending(db_session, folder / "Benchy.3mf")

    await remove_virtual_printer_data(db_session)

    archives = sorted(await _archives(db_session), key=lambda a: a.id)
    assert len({a.file_path for a in archives}) == 2
    assert [(data_dir / a.file_path).read_bytes() for a in archives] == contents


async def test_startup_runs_the_upgrade(data_dir, tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'install.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "async_session", sessions)
    try:
        await database.init_db()
        async with sessions() as db:
            await _legacy_tables(db)
            await _pending(db, _make_3mf(data_dir / "virtual_printer" / "uploads" / "1" / "boot.3mf"))

        await database.init_db()

        async with sessions() as db:
            assert len(await _archives(db)) == 1
            assert "pending_uploads" not in await _tables(db)
    finally:
        await engine.dispose()


async def test_postgres_backup_keeps_uploads_still_to_be_archived(db_session, tmp_path):
    await _legacy_tables(db_session)
    await _pending(db_session, "/data/virtual_printer/uploads/1/a.3mf", notes="keep")
    await _pending(db_session, "/data/virtual_printer/uploads/1/b.3mf", status="archived")
    target = sqlite3.connect(tmp_path / "backup.db")

    await export_pending_uploads(await db_session.connection(), target)

    assert target.execute("SELECT filename, notes FROM pending_uploads").fetchall() == [("a.3mf", "keep")]
    target.close()


async def test_postgres_backup_adds_nothing_once_upgraded(db_session, tmp_path):
    target = sqlite3.connect(tmp_path / "backup.db")

    await export_pending_uploads(await db_session.connection(), target)

    assert target.execute("SELECT name FROM sqlite_master").fetchall() == []
    target.close()


async def test_postgres_restore_copies_pending_uploads(tmp_path):
    from backend.app.api.routes.settings import _import_sqlite_to_postgres

    source = sqlite3.connect(tmp_path / "backup.db")
    source.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT)")
    source.commit()
    source.close()
    conn = MagicMock(execute=AsyncMock(), run_sync=AsyncMock())
    begin = MagicMock(__aenter__=AsyncMock(return_value=conn), __aexit__=AsyncMock(return_value=False))
    engine = MagicMock(begin=MagicMock(return_value=begin), dispose=AsyncMock())

    with (
        patch.object(database, "_create_engine", return_value=engine),
        patch("backend.app.services.virtual_printer_removal.copy_pending_uploads", AsyncMock()) as copy,
    ):
        await _import_sqlite_to_postgres(tmp_path / "backup.db", "postgresql+asyncpg://x/x")

    copy.assert_awaited_once()
    assert copy.await_args.args[1] is conn


async def test_file_that_cannot_be_deleted_is_named_in_the_log(db_session, data_dir, monkeypatch, caplog):
    await _legacy_tables(db_session)
    (data_dir / "virtual_printer" / "certs").mkdir(parents=True, exist_ok=True)

    def refuse(path, ignore_errors=False):
        if not ignore_errors:
            raise PermissionError(13, "Permission denied", str(path / "ca.key"))

    monkeypatch.setattr("backend.app.services.virtual_printer_removal.shutil.rmtree", refuse)

    await remove_virtual_printer_data(db_session)

    assert "ca.key" in caplog.text
    assert "delete it by hand" in caplog.text


async def test_upload_that_cannot_be_read_is_kept_and_does_not_stop_startup(db_session, data_dir, monkeypatch):
    await _legacy_tables(db_session)
    await _pending(db_session, data_dir / "virtual_printer" / "uploads" / "1" / "locked.3mf")

    real_stat = Path.stat

    def refuse(path, **kwargs):
        if path.name == "locked.3mf":
            raise PermissionError(13, "Permission denied", str(path))
        return real_stat(path, **kwargs)

    monkeypatch.setattr(Path, "stat", refuse)
    monkeypatch.setattr(Path, "is_file", lambda path: False)  # what Python 3.14 answers

    await remove_virtual_printer_data(db_session)

    assert "pending_uploads" in await _tables(db_session)


async def test_missing_path_outside_the_data_folder_is_kept(db_session, data_dir):
    await _legacy_tables(db_session)
    # A Windows path restored on Linux is one relative component whose parent is ".".
    await _pending(db_session, "C:\\grove\\virtual_printer\\uploads\\1\\a.3mf")

    await remove_virtual_printer_data(db_session)

    assert "pending_uploads" in await _tables(db_session)


async def test_failed_copy_leaves_no_archive_folder(db_session, data_dir, monkeypatch):
    await _legacy_tables(db_session)
    await _pending(db_session, _make_3mf(data_dir / "virtual_printer" / "uploads" / "1" / "a.3mf"))

    def full(source, dest):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("backend.app.services.archive._copy_and_fsync", full)

    await remove_virtual_printer_data(db_session)

    assert list((data_dir / "archive" / "unassigned").iterdir()) == []


async def test_old_location_that_cannot_be_read_still_finds_the_moved_upload(db_session, data_dir, monkeypatch):
    await _legacy_tables(db_session)
    _make_3mf(data_dir / "virtual_printer" / "uploads" / "1" / "a.3mf")
    await _pending(db_session, "/old/virtual_printer/uploads/1/a.3mf")
    real_is_file = Path.is_file

    def refuse(path):
        if path.parts[:2] == ("/", "old"):
            raise PermissionError(13, "Permission denied", str(path))
        return real_is_file(path)

    monkeypatch.setattr(Path, "is_file", refuse)

    await remove_virtual_printer_data(db_session)

    assert len(await _archives(db_session)) == 1


async def test_interrupted_folder_removal_is_finished_at_the_next_start(db_session, data_dir, monkeypatch):
    await _legacy_tables(db_session)

    def killed():
        raise KeyboardInterrupt

    with monkeypatch.context() as patched:
        patched.setattr("backend.app.services.virtual_printer_removal._remove_data_folder", killed)
        with pytest.raises(KeyboardInterrupt):
            await remove_virtual_printer_data(db_session)
    await db_session.rollback()

    await remove_virtual_printer_data(db_session)

    assert not (data_dir / "virtual_printer").exists()


async def test_failure_while_taking_an_upload_over_leaves_one_archive_after_the_retry(
    db_session, data_dir, monkeypatch
):
    await _legacy_tables(db_session)
    upload = _make_3mf(data_dir / "virtual_printer" / "uploads" / "1" / "a.3mf")
    await _pending(db_session, upload, tags="mine", notes="keep")
    real_execute = db_session.execute
    failures = [OSError(5, "I/O error")]

    async def fail_to_remove_the_pending_row_once(statement, *args, **kwargs):
        if failures and str(statement).startswith("DELETE FROM pending_uploads"):
            raise failures.pop()
        return await real_execute(statement, *args, **kwargs)

    monkeypatch.setattr(db_session, "execute", fail_to_remove_the_pending_row_once)

    await remove_virtual_printer_data(db_session)
    await remove_virtual_printer_data(db_session)

    assert not failures, "the failure was never injected"
    assert [(a.tags, a.notes) for a in await _archives(db_session)] == [("mine", "keep")]
    assert len(list((data_dir / "archive" / "unassigned").iterdir())) == 1
