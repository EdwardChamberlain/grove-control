"""The scheduler runs a pass on queue events instead of waiting out the poll interval (#418)."""

import asyncio
import time
from unittest.mock import AsyncMock, patch

import pytest

from backend.app.services.print_scheduler import PrintScheduler
from backend.app.services.printer_manager import PrinterManager


async def _run_until(scheduler: PrintScheduler, passes: int, check_queue: AsyncMock, timeout: float):
    """Run the loop until ``check_queue`` has been awaited ``passes`` times."""
    task = asyncio.create_task(scheduler.run())
    try:
        async with asyncio.timeout(timeout):
            while check_queue.await_count < passes:
                await asyncio.sleep(0.01)
    finally:
        scheduler.stop()
        await asyncio.wait_for(task, timeout=2)


class TestSchedulerWake:
    @pytest.mark.asyncio
    async def test_wake_cuts_the_poll_interval_short(self):
        scheduler = PrintScheduler()
        scheduler._check_interval = 60
        check_queue = AsyncMock(return_value=False)
        with (
            patch.object(scheduler, "check_queue", check_queue),
            patch.object(scheduler, "_clear_stale_dispatch_claims", AsyncMock()),
        ):
            task = asyncio.create_task(scheduler.run())
            try:
                async with asyncio.timeout(2):
                    while check_queue.await_count < 1:
                        await asyncio.sleep(0.01)
                await asyncio.sleep(0.05)
                assert check_queue.await_count == 1  # idle, waiting out the interval
                scheduler.wake()
                async with asyncio.timeout(2):
                    while check_queue.await_count < 2:
                        await asyncio.sleep(0.01)
            finally:
                scheduler.stop()
                await asyncio.wait_for(task, timeout=2)

    @pytest.mark.asyncio
    async def test_poll_interval_still_runs_without_a_wake(self):
        scheduler = PrintScheduler()
        scheduler._check_interval = 0.05
        check_queue = AsyncMock(return_value=False)
        with (
            patch.object(scheduler, "check_queue", check_queue),
            patch.object(scheduler, "_clear_stale_dispatch_claims", AsyncMock()),
        ):
            await _run_until(scheduler, 3, check_queue, timeout=2)

    @pytest.mark.asyncio
    async def test_wake_during_a_pass_triggers_another_pass(self):
        scheduler = PrintScheduler()
        scheduler._check_interval = 60
        calls = 0

        async def check_queue():
            nonlocal calls
            calls += 1
            if calls == 1:
                scheduler.wake()  # arrives mid-pass
            return False

        mock = AsyncMock(side_effect=check_queue)
        with (
            patch.object(scheduler, "check_queue", mock),
            patch.object(scheduler, "_clear_stale_dispatch_claims", AsyncMock()),
        ):
            await _run_until(scheduler, 2, mock, timeout=2)

    @pytest.mark.asyncio
    async def test_stop_exits_without_waiting_for_the_interval(self):
        scheduler = PrintScheduler()
        scheduler._check_interval = 60
        check_queue = AsyncMock(return_value=False)
        with (
            patch.object(scheduler, "check_queue", check_queue),
            patch.object(scheduler, "_clear_stale_dispatch_claims", AsyncMock()),
        ):
            task = asyncio.create_task(scheduler.run())
            async with asyncio.timeout(2):
                while check_queue.await_count < 1:
                    await asyncio.sleep(0.01)
            started = time.monotonic()
            scheduler.stop()
            await asyncio.wait_for(task, timeout=5)
            assert time.monotonic() - started < 5  # far below the 60s interval
            assert check_queue.await_count == 1  # exited without another pass

    def test_wake_without_a_running_loop_is_harmless(self):
        PrintScheduler().wake()


class TestPlateClearWakesScheduler:
    @pytest.mark.asyncio
    async def test_door_cycle_clear_wakes_the_scheduler(self):
        manager = PrinterManager()
        manager.set_awaiting_plate_clear(1, True)
        with (
            patch.object(manager, "_door_cycle_setting_enabled", AsyncMock(return_value=True)),
            patch("backend.app.services.print_scheduler.scheduler.wake") as wake,
        ):
            await manager._clear_plate_after_door_cycle(1)
        assert manager.is_awaiting_plate_clear(1) is False
        wake.assert_called_once()

    @pytest.mark.asyncio
    async def test_door_cycle_with_the_setting_off_does_not_wake(self):
        manager = PrinterManager()
        manager.set_awaiting_plate_clear(1, True)
        with (
            patch.object(manager, "_door_cycle_setting_enabled", AsyncMock(return_value=False)),
            patch("backend.app.services.print_scheduler.scheduler.wake") as wake,
        ):
            await manager._clear_plate_after_door_cycle(1)
        wake.assert_not_called()

    @pytest.mark.asyncio
    async def test_lowering_the_gate_directly_does_not_wake(self):
        """The scheduler lowers the gate itself on every dispatch; that must not wake it."""
        manager = PrinterManager()
        manager._loop = asyncio.get_running_loop()
        manager.set_awaiting_plate_clear(1, True)
        with (
            patch.object(manager, "_persist_awaiting_plate_clear", AsyncMock()),
            patch.object(manager, "_broadcast_status_change", AsyncMock()),
            patch("backend.app.services.print_scheduler.scheduler.wake") as wake,
        ):
            manager.set_awaiting_plate_clear(1, False)
            await asyncio.sleep(0.05)
        wake.assert_not_called()
