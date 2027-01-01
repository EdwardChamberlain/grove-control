"""A failed ``archive_print`` leaves nothing on disk (#527)."""

import asyncio
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import select

from backend.app.core.config import settings
from backend.app.models.archive import PrintArchive
from backend.app.services.archive import ArchiveService


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "base_dir", tmp_path)
    monkeypatch.setattr(settings, "archive_dir", tmp_path / "archive")
    path = tmp_path / "part.3mf"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("Metadata/plate_1.png", b"png")
    return path


def _full_disk(*args, **kwargs):
    raise OSError(28, "No space left on device")


def _folders() -> list[Path]:
    return list((settings.archive_dir / "unassigned").iterdir())


@pytest.mark.parametrize("step", ["copy", "thumbnail", "commit"])
async def test_failure_at_any_step_removes_the_new_folder(db_session, source, monkeypatch, step):
    if step == "copy":
        monkeypatch.setattr("backend.app.services.archive._copy_and_fsync", _full_disk)
    elif step == "thumbnail":
        monkeypatch.setattr(Path, "write_bytes", _full_disk)
    else:
        monkeypatch.setattr(db_session, "commit", _full_disk)

    with pytest.raises(OSError):
        await ArchiveService(db_session).archive_print(printer_id=None, source_file=source)

    assert _folders() == []


@pytest.mark.parametrize("error", [OSError("connection lost"), asyncio.CancelledError()])
async def test_commit_that_saves_the_row_and_then_fails_keeps_the_file(db_session, source, monkeypatch, error):
    real_commit = db_session.commit

    async def commit_then_fail():
        await real_commit()
        raise error

    monkeypatch.setattr(db_session, "commit", commit_then_fail)

    with pytest.raises(type(error)):
        await ArchiveService(db_session).archive_print(printer_id=None, source_file=source)

    archive = (await db_session.execute(select(PrintArchive))).scalar_one()
    assert (settings.base_dir / archive.file_path).is_file()


async def test_keeps_the_file_when_it_cannot_tell_whether_the_row_was_saved(db_session, source, monkeypatch):
    real_commit = db_session.commit

    async def connection_lost(*args, **kwargs):
        raise OSError("connection lost")

    async def commit_then_lose_the_connection():
        await real_commit()
        monkeypatch.setattr(db_session, "execute", connection_lost)
        await connection_lost()

    monkeypatch.setattr(db_session, "commit", commit_then_lose_the_connection)

    with pytest.raises(OSError):
        await ArchiveService(db_session).archive_print(printer_id=None, source_file=source)

    assert len(_folders()) == 1


async def test_cancelled_while_inserting_removes_the_folder(db_session, source, monkeypatch):
    async def cancelled():
        raise asyncio.CancelledError

    monkeypatch.setattr(db_session, "flush", cancelled)

    with pytest.raises(asyncio.CancelledError):
        await ArchiveService(db_session).archive_print(printer_id=None, source_file=source)

    assert _folders() == []


async def test_cancelled_while_checking_for_the_row_keeps_the_file(db_session, source, monkeypatch):
    real_commit = db_session.commit

    async def cancelled(*args, **kwargs):
        raise asyncio.CancelledError

    async def commit_then_fail():
        await real_commit()
        monkeypatch.setattr(db_session, "execute", cancelled)
        raise OSError("connection lost")

    monkeypatch.setattr(db_session, "commit", commit_then_fail)

    with pytest.raises(asyncio.CancelledError):
        await ArchiveService(db_session).archive_print(printer_id=None, source_file=source)

    assert len(_folders()) == 1


async def test_corrupted_copy_leaves_no_folder_even_if_the_file_cannot_be_unlinked(db_session, source, monkeypatch):
    monkeypatch.setattr("backend.app.services.archive._copy_and_fsync", lambda src, dst: dst.write_bytes(b"bad"))
    monkeypatch.setattr(Path, "unlink", _full_disk)

    assert await ArchiveService(db_session).archive_print(printer_id=None, source_file=source) is None

    assert _folders() == []


async def test_success_keeps_the_folder(db_session, source):
    archive = await ArchiveService(db_session).archive_print(printer_id=None, source_file=source)

    assert (settings.base_dir / archive.file_path).is_file()
