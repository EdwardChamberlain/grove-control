"""One-off upgrade migration for the removed virtual printer (#512).

Uploads that were still awaiting review are added to Archives, then the
virtual printer's tables, settings and data folder are removed. An upload whose
file was deleted is dropped with a warning. Any other upload that cannot be
archived, including when the whole uploads folder is missing, keeps its row and
is retried at the next start.
"""

import logging
import shutil
import sqlite3
from pathlib import Path

from sqlalchemy import Column, Integer, MetaData, String, Table, Text, inspect, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from backend.app.core.config import settings
from backend.app.models.archive import PrintArchive
from backend.app.services.archive import ArchiveService

logger = logging.getLogger(__name__)

# Read while uploads are archived, so it is deleted only once none are left.
_NAME_SOURCE_KEY = "virtual_printer_archive_name_source"


_PENDING_UPLOADS_DDL = (
    "CREATE TABLE pending_uploads (id INTEGER PRIMARY KEY, filename VARCHAR(255), file_path VARCHAR(500),"
    " status VARCHAR(20), tags TEXT, notes TEXT, project_id INTEGER)"
)

# The parts of the removed table the migration reads, for a database that no longer has a model for it.
_pending_uploads = Table(
    "pending_uploads",
    MetaData(),
    Column("id", Integer, primary_key=True),
    Column("filename", String(255)),
    Column("file_path", String(500)),
    Column("status", String(20)),
    Column("tags", Text),
    Column("notes", Text),
    Column("project_id", Integer),
)


async def export_pending_uploads(source: AsyncConnection, target: sqlite3.Connection) -> None:
    """Keep uploads still awaiting a retry in a PostgreSQL backup.

    The export only writes tables that still have a model.
    """
    if not await source.run_sync(lambda conn: inspect(conn).has_table("pending_uploads")):
        return
    columns = _pending_uploads.columns.keys()
    result = await source.execute(text("SELECT * FROM pending_uploads WHERE status = 'pending'"))
    rows = [tuple(row.get(name) for name in columns) for row in result.mappings()]
    target.execute(_PENDING_UPLOADS_DDL)
    target.executemany("INSERT INTO pending_uploads VALUES (?, ?, ?, ?, ?, ?, ?)", rows)


def _has_pending_uploads(source: sqlite3.Connection) -> bool:
    return bool(source.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pending_uploads'").fetchone())


def _pending_rows(source: sqlite3.Connection) -> list[dict]:
    """The uploads still awaiting review in a SQLite database that has the table."""
    cursor = source.execute("SELECT * FROM pending_uploads WHERE status = 'pending'")
    names = [column[0] for column in cursor.description]
    wanted = set(_pending_uploads.columns.keys())
    return [{name: value for name, value in zip(names, row, strict=True) if name in wanted} for row in cursor]


async def copy_pending_uploads(source: sqlite3.Connection, target: AsyncConnection) -> None:
    """Carry pending uploads across a SQLite backup to PostgreSQL restore.

    The import only copies tables that still have a model, so without this an older
    backup's uploads would never reach ``remove_virtual_printer_data``.
    """
    if not _has_pending_uploads(source):
        return
    rows = _pending_rows(source)
    await target.run_sync(_pending_uploads.create, checkfirst=True)
    if rows:
        await target.execute(_pending_uploads.insert(), rows)


def carry_pending_uploads(source: sqlite3.Connection, target: sqlite3.Connection) -> None:
    """Carry pending uploads into a database rebuilt by ``scripts/rebuild_database.py``.

    The table is created even when there are none, so the next start still removes
    the virtual printer's settings and data folder.
    """
    rows = _pending_rows(source) if _has_pending_uploads(source) else []
    target.execute(_PENDING_UPLOADS_DDL)
    columns = _pending_uploads.columns.keys()
    target.executemany(
        "INSERT INTO pending_uploads VALUES (?, ?, ?, ?, ?, ?, ?)",
        [tuple(row.get(name) for name in columns) for row in rows],
    )


def _upload_path(stored_path: str) -> Path:
    """Locate an upload, including after the data directory has moved (restore, new host)."""
    path = Path(stored_path)
    try:
        found = path.is_file()
    except OSError:
        found = False  # an old location this install may not even look into
    if found or "virtual_printer" not in path.parts:
        return path
    start = len(path.parts) - 1 - path.parts[::-1].index("virtual_printer")
    relative = Path(*path.parts[start:])
    if ".." in relative.parts:
        return path
    return settings.base_dir / relative  # SEC-PATH-OK: relative starts at virtual_printer/ and has no ".."


async def _archive_pending_uploads(db: AsyncSession) -> int:
    """Archive every upload still awaiting review. Returns how many failed."""
    name_source = (
        await db.execute(text("SELECT value FROM settings WHERE key = :key"), {"key": _NAME_SOURCE_KEY})
    ).scalar_one_or_none()
    # SELECT * because installs predating a column simply do not have it.
    rows = (await db.execute(text("SELECT * FROM pending_uploads WHERE status = 'pending'"))).mappings().all()

    failed = 0
    for row in [dict(row) for row in rows]:
        try:
            source = _upload_path(row["file_path"])
            try:
                # Not is_file(): from Python 3.14 it also answers False for a file it may not read.
                source.stat()
            except FileNotFoundError:
                # A file gone while the uploads folder is still there was deleted: the old app
                # could remove a file, or a whole virtual printer's folder, and leave the row.
                # Without the uploads folder it may only be unmounted or not yet restored.
                uploads = settings.base_dir / "virtual_printer" / "uploads"
                if source.is_relative_to(uploads) and uploads.is_dir():
                    logger.warning(
                        "Dropping pending upload %s (tags: %s, notes: %s): its file %s was deleted",
                        row["filename"],
                        row.get("tags"),
                        row.get("notes"),
                        source,
                    )
                    await db.execute(text("DELETE FROM pending_uploads WHERE id = :id"), {"id": row["id"]})
                    await db.commit()
                    continue
                raise

            async def take_over(archive: PrintArchive, row: dict = row) -> None:
                # Saved with the archive, so an upload is never archived twice or half done.
                archive.tags = row.get("tags")
                archive.notes = row.get("notes")
                await db.execute(text("DELETE FROM pending_uploads WHERE id = :id"), {"id": row["id"]})

            archive = await ArchiveService(db).archive_print(
                printer_id=None,
                source_file=source,
                print_data={"status": "archived"},
                project_id=row.get("project_id"),
                prefer_filename_for_name=name_source == "filename",
                before_commit=take_over,
            )
            if archive is None:
                raise RuntimeError("the file could not be copied into the archive")
            logger.info("Archived pending upload %s as archive %s", row["filename"], archive.id)
        except Exception:
            await db.rollback()
            logger.error(
                "Could not archive pending upload %s; keeping it and retrying at the next start",
                row["filename"],
                exc_info=True,
            )
            failed += 1
    return failed


def _remove_data_folder() -> None:
    folder = settings.base_dir / "virtual_printer"
    try:
        if not folder.is_dir():
            return
        # Empty it first: the folder itself may be a Docker mount that cannot be removed.
        items = list(folder.iterdir())
    except OSError as e:
        logger.warning("Could not delete the contents of %s, delete it by hand: %s", folder, e)
        return
    for item in items:
        try:
            if item.is_dir() and not item.is_symlink():
                shutil.rmtree(item)
            else:
                item.unlink()
        except OSError as e:
            logger.warning("Could not delete %s, delete it by hand: %s", item, e)
            shutil.rmtree(item, ignore_errors=True)  # still remove what can be removed
    try:
        folder.rmdir()
    except OSError as e:
        logger.warning("Could not delete %s: %s", folder, e)  # normal for a mounted volume


async def remove_virtual_printer_data(db: AsyncSession) -> None:
    """Carry an existing install over. Does nothing once it has completed."""
    connection = await db.connection()
    tables = set(await connection.run_sync(lambda conn: inspect(conn).get_table_names()))
    if not tables & {"virtual_printers", "pending_uploads"}:
        return

    failed = await _archive_pending_uploads(db) if "pending_uploads" in tables else 0

    await db.execute(text("DROP TABLE IF EXISTS virtual_printers"))
    await db.execute(
        text("DELETE FROM settings WHERE key LIKE 'virtual!_printer!_%' ESCAPE '!' AND key != :keep"),
        {"keep": _NAME_SOURCE_KEY},
    )
    if failed:
        await db.commit()
        return

    # Before the tables go, so that an interrupted start comes back here.
    _remove_data_folder()
    await db.execute(text("DROP TABLE IF EXISTS pending_uploads"))
    await db.execute(text("DELETE FROM settings WHERE key = :key"), {"key": _NAME_SOURCE_KEY})
    await db.commit()
    logger.info("Virtual printer data removed")
