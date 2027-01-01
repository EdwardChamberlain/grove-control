"""A failed ``archive_print`` leaves nothing on disk (#527)."""

import zipfile
from pathlib import Path

import pytest

from backend.app.core.config import settings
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


async def test_success_keeps_the_folder(db_session, source):
    archive = await ArchiveService(db_session).archive_print(printer_id=None, source_file=source)

    assert (settings.base_dir / archive.file_path).is_file()
