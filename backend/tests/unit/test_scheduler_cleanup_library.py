from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import backend.app.models  # noqa: F401 - populate Base.metadata
import backend.app.services.print_scheduler as scheduler_module
from backend.app.core.database import Base
from backend.app.models.archive import PrintArchive
from backend.app.models.library import LibraryFile, LibraryFolder
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.printer import Printer
from backend.app.services.library_trash import release_queue_references
from backend.app.services.print_scheduler import PrintScheduler
from backend.app.services.queue_hold import set_queue_held
from backend.app.services.temporary_files import has_live_reference


@pytest.fixture
async def queue_factory(tmp_path):
    # A file database, so each session has its own connection and lock, as in production.
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'queue.db'}", connect_args={"timeout": 2})
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_maker = async_sessionmaker(engine, expire_on_commit=False)
    case_counter = 0

    async def make_case(
        *,
        cleanup=True,
        is_external=False,
        thumbnail_path=None,
        wait_for_drying_complete=False,
        in_temporary=False,
        other_item_status=None,
        queued_minutes_ago=10,
    ):
        nonlocal case_counter
        case_counter += 1

        base_dir = tmp_path / f"case-{case_counter}"
        base_dir.mkdir()
        source_path = base_dir / "library" / f"source-{case_counter}.3mf"
        source_path.parent.mkdir()
        source_path.write_bytes(b"library source")

        thumbnail_actual_path = None
        thumbnail_db_path = None
        if thumbnail_path == "relative":
            thumbnail_db_path = f"thumbs/preview-{case_counter}.png"
            thumbnail_actual_path = base_dir / thumbnail_db_path
        elif thumbnail_path == "absolute":
            thumbnail_actual_path = tmp_path / f"absolute-preview-{case_counter}.png"
            thumbnail_db_path = str(thumbnail_actual_path)
        elif thumbnail_path is not None:
            thumbnail_actual_path = Path(thumbnail_path)
            thumbnail_db_path = str(thumbnail_path)

        if thumbnail_actual_path:
            thumbnail_actual_path.parent.mkdir(parents=True, exist_ok=True)
            thumbnail_actual_path.write_bytes(b"thumbnail")

        async with session_maker() as db:
            printer = Printer(
                name=f"Printer {case_counter}",
                serial_number=f"SERIAL-{case_counter}",
                ip_address="127.0.0.1",
                access_code="access-code",
                model="X1C",
            )
            library_file = LibraryFile(
                filename=f"source-{case_counter}.3mf",
                file_path=str(source_path),
                file_type="3mf",
                file_size=source_path.stat().st_size,
                file_hash=None,
                thumbnail_path=thumbnail_db_path,
                file_metadata=None,
                is_external=is_external,
            )
            db.add_all([printer, library_file])
            await db.flush()

            # Past the dispatch grace by default so removal is decided by
            # live references alone (#237).
            queued_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=queued_minutes_ago)

            if in_temporary:
                from backend.app.services.temporary_files import TEMPORARY_FOLDER_KEY

                folder = await db.scalar(select(LibraryFolder).where(LibraryFolder.system_key == TEMPORARY_FOLDER_KEY))
                if folder is None:
                    folder = LibraryFolder(name="Temporary Files", system_key=TEMPORARY_FOLDER_KEY)
                    db.add(folder)
                    await db.flush()
                library_file.folder_id = folder.id

            if other_item_status is not None:
                # A second job sharing the same source (multi-printer, plates, quantity).
                db.add(
                    PrintQueueItem(
                        printer_id=printer.id,
                        library_file_id=library_file.id,
                        status=other_item_status,
                        created_at=queued_at,
                    )
                )

            item = PrintQueueItem(
                printer_id=printer.id,
                library_file_id=library_file.id,
                status="pending",
                cleanup_library_after_dispatch=cleanup,
                wait_for_drying_complete=wait_for_drying_complete,
                bed_levelling="on",
                flow_cali="off",
                vibration_cali=True,
                layer_inspect=False,
                timelapse=False,
                use_ams=True,
                nozzle_offset_cali="on",
                created_at=queued_at,
            )
            db.add(item)
            await db.commit()

            return SimpleNamespace(
                session_maker=session_maker,
                base_dir=base_dir,
                source_path=source_path,
                thumbnail_path=thumbnail_actual_path,
                printer_id=printer.id,
                library_file_id=library_file.id,
                queue_item_id=item.id,
                archive_path=None,
                upload=AsyncMock(return_value=True),
                start_print=MagicMock(return_value=True),
                stop_drying=MagicMock(return_value=True),
            )

    try:
        yield make_case
    finally:
        await engine.dispose()


async def _dispatch_library_item(
    ctx,
    *,
    archive_failure=False,
    unlink_side_effect=None,
    printer_status=None,
    printer_statuses=None,
    claimed=False,
    heat_soak_complete=False,
):
    scheduler = PrintScheduler()

    async def archive_print(self, *, printer_id, source_file, original_filename, created_by_id=None, project_id=None):
        if archive_failure:
            raise RuntimeError("archive copy failed")

        archive_rel_path = Path("archives") / f"archive-{ctx.queue_item_id}.3mf"
        ctx.archive_path = ctx.base_dir / archive_rel_path
        ctx.archive_path.parent.mkdir(parents=True, exist_ok=True)
        ctx.archive_path.write_bytes(Path(source_file).read_bytes())

        archive = PrintArchive(
            printer_id=printer_id,
            filename=original_filename,
            file_path=str(archive_rel_path),
            file_size=ctx.archive_path.stat().st_size,
            content_hash=None,
            thumbnail_path=None,
            timelapse_path=None,
            print_time_seconds=120,
            status="completed",
            project_id=project_id,
            created_by_id=created_by_id,
        )
        self.db.add(archive)
        await self.db.flush()
        return archive

    status_mock = (
        MagicMock(side_effect=printer_statuses)
        if printer_statuses is not None
        else MagicMock(return_value=printer_status)
    )
    patches = [
        patch.object(scheduler_module.settings, "base_dir", ctx.base_dir),
        patch("backend.app.services.archive.ArchiveService.archive_print", new=archive_print),
        patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
        patch(
            "backend.app.services.print_scheduler.printer_manager.get_status",
            status_mock,
        ),
        patch(
            "backend.app.services.print_scheduler.printer_manager.send_drying_command",
            ctx.stop_drying,
        ),
        patch("backend.app.services.print_scheduler.printer_manager.start_print", ctx.start_print),
        patch("backend.app.services.print_scheduler.printer_manager.set_awaiting_plate_clear", MagicMock()),
        patch(
            "backend.app.services.print_scheduler.get_ftp_retry_settings", AsyncMock(return_value=(False, 0, 0, 1.0))
        ),
        patch("backend.app.services.print_scheduler.delete_file_async", AsyncMock(return_value=True)),
        patch("backend.app.services.print_scheduler.upload_file_async", ctx.upload),
        patch("backend.app.services.print_scheduler.cache_3mf_download", MagicMock()),
        patch("backend.app.services.notification_service.notification_service.on_queue_job_started", AsyncMock()),
        patch("backend.app.services.notification_service.notification_service.on_queue_job_failed", AsyncMock()),
        patch("backend.app.services.mqtt_relay.mqtt_relay.on_queue_job_started", AsyncMock()),
        patch.object(scheduler, "_propagate_owner_to_printer_manager", AsyncMock()),
        patch("backend.app.services.print_scheduler.assign_trays", AsyncMock(return_value=(None, None))),
        patch.object(scheduler, "_power_off_if_needed", AsyncMock()),
        patch.object(scheduler, "_schedule_dispatch_confirmation", MagicMock()),
    ]
    if unlink_side_effect:
        patches.append(patch.object(type(ctx.source_path), "unlink", unlink_side_effect))

    with ExitStack() as stack:
        for patcher in patches:
            stack.enter_context(patcher)

        async with ctx.session_maker() as db:
            item = await db.get(PrintQueueItem, ctx.queue_item_id)
            if claimed:
                # A scheduler worker claims the row before dispatching it.
                item.dispatching_at = datetime.now(timezone.utc)
                await db.commit()
            await scheduler._start_print(db, item, heat_soak_complete=heat_soak_complete)


async def _queue_snapshot(ctx):
    async with ctx.session_maker() as db:
        item = await db.get(PrintQueueItem, ctx.queue_item_id)
        library_file = await db.get(LibraryFile, ctx.library_file_id)
        archive = await db.get(PrintArchive, item.archive_id) if item.archive_id else None
        return item, library_file, archive


@pytest.mark.asyncio
async def test_cleanup_unlinks_library_file_and_removes_db_row(queue_factory):
    ctx = await queue_factory(cleanup=True)

    await _dispatch_library_item(ctx)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "dispatching"
    assert item.library_file_id is None
    assert item.archive_id == archive.id
    assert library_file is None
    assert not ctx.source_path.exists()


@pytest.mark.asyncio
async def test_external_library_file_skips_cleanup(queue_factory):
    ctx = await queue_factory(cleanup=True, is_external=True)

    await _dispatch_library_item(ctx)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "dispatching"
    assert item.library_file_id == ctx.library_file_id
    assert item.archive_id == archive.id
    assert library_file is not None
    assert ctx.source_path.exists()


@pytest.mark.asyncio
async def test_archive_creation_failure_skips_cleanup_and_dispatch(queue_factory):
    ctx = await queue_factory(cleanup=True, thumbnail_path="relative")

    await _dispatch_library_item(ctx, archive_failure=True)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "failed"
    assert item.error_message == "Failed to create archive from library file"
    assert item.archive_id is None
    assert archive is None
    assert library_file is not None
    assert ctx.source_path.exists()
    assert ctx.thumbnail_path.exists()
    ctx.upload.assert_not_awaited()
    ctx.start_print.assert_not_called()


@pytest.mark.parametrize("thumbnail_path", ["absolute", "relative"])
@pytest.mark.asyncio
async def test_cleanup_resolves_absolute_and_relative_thumbnail_paths(queue_factory, thumbnail_path):
    ctx = await queue_factory(cleanup=True, thumbnail_path=thumbnail_path)

    await _dispatch_library_item(ctx)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "dispatching"
    assert item.archive_id == archive.id
    assert library_file is None
    assert not ctx.source_path.exists()
    assert not ctx.thumbnail_path.exists()


@pytest.mark.asyncio
async def test_archive_copy_survives_library_cleanup(queue_factory):
    ctx = await queue_factory(cleanup=True)

    await _dispatch_library_item(ctx)

    assert not ctx.source_path.exists()
    assert ctx.archive_path.exists()
    assert ctx.archive_path.read_bytes() == b"library source"
    uploaded_path = ctx.upload.await_args.args[2]
    assert uploaded_path == ctx.archive_path


@pytest.mark.asyncio
async def test_final_dispatch_boundary_stops_new_drying_and_does_not_send_print(queue_factory):
    """Drying that begins during upload must still block project_file."""
    ctx = await queue_factory(cleanup=False)
    status = SimpleNamespace(raw_data={"ams": [{"id": 0, "dry_time": 120}]})

    await _dispatch_library_item(ctx, printer_status=status)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "pending"
    assert item.waiting_reason == "Stopping AMS drying before dispatch"
    assert library_file is not None
    # Not dispatched, so still no archive link: the job keeps guarding its library file.
    assert archive is None
    ctx.stop_drying.assert_called_once_with(ctx.printer_id, 0, 0, 0, mode=0)
    ctx.start_print.assert_not_called()


@pytest.mark.asyncio
async def test_final_dispatch_boundary_can_wait_for_natural_drying_completion(queue_factory):
    ctx = await queue_factory(cleanup=False, wait_for_drying_complete=True)
    status = SimpleNamespace(raw_data={"ams": [{"id": 128, "dry_time": 45}]})

    await _dispatch_library_item(ctx, printer_status=status)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "pending"
    assert item.waiting_reason == "Waiting for AMS drying to complete"
    assert library_file is not None
    # Not dispatched, so still no archive link: the job keeps guarding its library file.
    assert archive is None
    ctx.stop_drying.assert_not_called()
    ctx.start_print.assert_not_called()


@pytest.mark.parametrize(
    ("wait_for_drying_complete", "waiting_reason"),
    [
        (False, "Stopping AMS drying before dispatch"),
        (True, "Waiting for AMS drying to complete"),
    ],
)
@pytest.mark.asyncio
async def test_command_boundary_releases_reservation_if_drying_starts_after_final_check(
    queue_factory,
    wait_for_drying_complete,
    waiting_reason,
):
    """Never publish project_file when drying starts during reservation setup."""
    ctx = await queue_factory(
        cleanup=True,
        wait_for_drying_complete=wait_for_drying_complete,
    )
    clear = SimpleNamespace(raw_data={"ams": [{"id": 0, "dry_time": 0}]})
    drying = SimpleNamespace(raw_data={"ams": [{"id": 0, "dry_time": 120}]})

    with (
        patch("backend.app.main.register_expected_print") as register_expected,
        patch("backend.app.main.unregister_expected_print") as unregister_expected,
        patch(
            "backend.app.services.print_scheduler.printer_manager.clear_current_print_user"
        ) as clear_current_print_user,
    ):
        await _dispatch_library_item(
            ctx,
            # First read: clear at the post-upload check. Second read: drying
            # at the command boundary. Under the stop-first policy, a third
            # read lets _stop_drying confirm which AMS still needs the command.
            printer_statuses=[clear, drying, drying],
        )

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "pending"
    assert item.dispatched_at is None
    assert item.dispatch_subtask_id is None
    assert item.waiting_reason == waiting_reason
    assert item.library_file_id is None
    assert item.archive_id == archive.id
    assert library_file is None
    assert ctx.archive_path.exists()
    register_expected.assert_called_once()
    unregister_expected.assert_called_once()
    clear_current_print_user.assert_called_once_with(ctx.printer_id)
    if wait_for_drying_complete:
        ctx.stop_drying.assert_not_called()
    else:
        ctx.stop_drying.assert_called_once_with(ctx.printer_id, 0, 0, 0, mode=0)
    ctx.start_print.assert_not_called()


@pytest.mark.asyncio
async def test_oserror_during_unlink_logs_orphan_path_and_does_not_crash_dispatch(queue_factory, caplog):
    ctx = await queue_factory(cleanup=True, thumbnail_path="relative")
    original_unlink = type(ctx.source_path).unlink

    def unlink_with_source_failure(path, *args, **kwargs):
        if Path(path) == ctx.source_path:
            raise OSError("permission denied")
        return original_unlink(path, *args, **kwargs)

    with caplog.at_level("WARNING", logger="backend.app.services.print_scheduler"):
        await _dispatch_library_item(ctx, unlink_side_effect=unlink_with_source_failure)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "dispatching"
    assert item.archive_id == archive.id
    assert item.library_file_id is None
    assert library_file is None
    assert ctx.source_path.exists()
    assert not ctx.thumbnail_path.exists()
    assert ctx.archive_path.exists()
    assert "TRANSIENT_LIBRARY_FILE_ORPHAN" in caplog.text
    assert str(ctx.source_path) in caplog.text
    assert "permission denied" in caplog.text


# ---- Temporary Files (#237) ------------------------------------------------


@pytest.mark.asyncio
async def test_temporary_file_is_removed_after_dispatch(queue_factory):
    ctx = await queue_factory(cleanup=False, in_temporary=True)

    await _dispatch_library_item(ctx)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "dispatching"
    assert item.library_file_id is None
    assert item.archive_id == archive.id
    assert library_file is None
    assert not ctx.source_path.exists()
    assert ctx.upload.await_args.args[2] == ctx.archive_path


@pytest.mark.asyncio
async def test_file_moved_out_of_temporary_survives_dispatch(queue_factory):
    """A File the user kept is an ordinary File, even for a legacy direct-upload row."""
    ctx = await queue_factory(cleanup=True, in_temporary=True)
    async with ctx.session_maker() as db:
        kept = LibraryFolder(name="Kept")
        db.add(kept)
        await db.flush()
        library_file = await db.get(LibraryFile, ctx.library_file_id)
        library_file.folder_id = kept.id
        await db.commit()

    await _dispatch_library_item(ctx)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "dispatching"
    assert item.library_file_id == ctx.library_file_id
    assert library_file is not None
    assert ctx.source_path.exists()


@pytest.mark.asyncio
async def test_ordinary_library_file_survives_dispatch(queue_factory):
    ctx = await queue_factory(cleanup=False)

    await _dispatch_library_item(ctx)

    _item, library_file, _archive = await _queue_snapshot(ctx)
    assert library_file is not None
    assert ctx.source_path.exists()


@pytest.mark.parametrize("other_status", ["pending", "skipped", "preheating"])
@pytest.mark.asyncio
async def test_shared_temporary_source_is_kept_while_another_job_needs_it(queue_factory, other_status):
    ctx = await queue_factory(cleanup=False, in_temporary=True, other_item_status=other_status)

    await _dispatch_library_item(ctx)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.status == "dispatching"
    assert item.archive_id == archive.id
    assert library_file is not None
    assert ctx.source_path.exists()
    # Uploads still come from Archive's copy so the last job can remove the File.
    assert ctx.upload.await_args.args[2] == ctx.archive_path


@pytest.mark.parametrize("other_status", ["completed", "cancelled", "failed", "printing"])
@pytest.mark.asyncio
async def test_shared_temporary_source_is_removed_when_other_jobs_are_done(queue_factory, other_status):
    ctx = await queue_factory(cleanup=False, in_temporary=True, other_item_status=other_status)

    await _dispatch_library_item(ctx)

    _item, library_file, _archive = await _queue_snapshot(ctx)
    assert library_file is None
    assert not ctx.source_path.exists()


@pytest.mark.asyncio
async def test_legacy_direct_upload_keeps_shared_source(queue_factory):
    ctx = await queue_factory(cleanup=True, other_item_status="pending")

    await _dispatch_library_item(ctx)

    _item, library_file, _archive = await _queue_snapshot(ctx)
    assert library_file is not None
    assert ctx.source_path.exists()


@pytest.mark.asyncio
async def test_recently_queued_temporary_file_waits_for_the_sweep(queue_factory):
    """The dialog queues one request per printer/plate, so a just-queued File
    may still be gaining jobs when the first one dispatches (#237)."""
    from backend.app.services.temporary_files import sweep_temporary_files

    ctx = await queue_factory(cleanup=False, in_temporary=True, queued_minutes_ago=0)

    await _dispatch_library_item(ctx)

    item, library_file, archive = await _queue_snapshot(ctx)
    assert item.archive_id == archive.id
    assert library_file is not None
    assert ctx.source_path.exists()
    assert ctx.upload.await_args.args[2] == ctx.archive_path

    async with ctx.session_maker() as db:
        later = datetime.now(timezone.utc) + timedelta(minutes=5)
        assert await sweep_temporary_files(db, now=later) == 1

    _item, library_file, _archive = await _queue_snapshot(ctx)
    assert library_file is None
    assert not ctx.source_path.exists()


def _hold_during_upload(ctx):
    async def upload(*_args, **_kwargs):
        async with ctx.session_maker() as db:
            await set_queue_held(db, True)
        return True

    ctx.upload.side_effect = upload


@pytest.mark.asyncio
async def test_hold_set_during_upload_stops_the_print(queue_factory):
    ctx = await queue_factory(cleanup=False)
    _hold_during_upload(ctx)

    await _dispatch_library_item(ctx, claimed=True)

    item, library_file, _archive = await _queue_snapshot(ctx)
    assert (item.status, item.dispatch_subtask_id) == ("pending", None)
    # Still an undispatched job: no archive link yet.
    assert item.archive_id is None
    assert library_file is not None
    ctx.upload.assert_awaited_once()
    ctx.start_print.assert_not_called()


@pytest.mark.asyncio
async def test_a_job_held_during_upload_still_guards_its_library_file(queue_factory):
    """The sweeper must not take its file, and deleting the file must still cancel it."""
    ctx = await queue_factory(cleanup=False, in_temporary=True)
    _hold_during_upload(ctx)
    await _dispatch_library_item(ctx, claimed=True)

    async with ctx.session_maker() as db:
        assert await has_live_reference(db, ctx.library_file_id)
        assert await release_queue_references(db, [ctx.library_file_id])
        await db.commit()

    item, _library_file, _archive = await _queue_snapshot(ctx)
    assert item.status == "cancelled"


@pytest.mark.asyncio
async def test_nothing_is_uploaded_when_already_held(queue_factory):
    ctx = await queue_factory(cleanup=False)
    async with ctx.session_maker() as db:
        await set_queue_held(db, True)

    await _dispatch_library_item(ctx, claimed=True)

    ctx.upload.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancel_during_a_failing_upload_is_not_overwritten(queue_factory):
    ctx = await queue_factory(cleanup=False)

    async def cancel_then_fail(*_args, **_kwargs):
        async with ctx.session_maker() as db:
            item = await db.get(PrintQueueItem, ctx.queue_item_id)
            item.status = "cancelled"
            await db.commit()
        return False

    ctx.upload.side_effect = cancel_then_fail

    await _dispatch_library_item(ctx, claimed=True)

    item, _library_file, _archive = await _queue_snapshot(ctx)
    assert item.status == "cancelled"


@pytest.mark.parametrize("heat_soak_complete", [False, True])
@pytest.mark.asyncio
async def test_a_job_held_during_upload_keeps_its_temporary_file(queue_factory, heat_soak_complete):
    ctx = await queue_factory(cleanup=False, in_temporary=True)
    if heat_soak_complete:
        async with ctx.session_maker() as db:
            item = await db.get(PrintQueueItem, ctx.queue_item_id)
            item.status = "dispatching"
            item.chamber_heat_soak = True
            await db.commit()
    _hold_during_upload(ctx)

    await _dispatch_library_item(ctx, claimed=not heat_soak_complete, heat_soak_complete=heat_soak_complete)

    item, library_file, _archive = await _queue_snapshot(ctx)
    assert item.library_file_id == ctx.library_file_id
    assert library_file is not None
    assert ctx.source_path.exists()
    ctx.start_print.assert_not_called()

    # Releasing the hold prints the same job, and only then is the file used up.
    async with ctx.session_maker() as db:
        await set_queue_held(db, False)
    if not heat_soak_complete:
        ctx.upload.side_effect = None
        await _dispatch_library_item(ctx, claimed=True)
        item, library_file, _archive = await _queue_snapshot(ctx)
        assert item.status == "dispatching"
        assert library_file is None
        assert not ctx.source_path.exists()
