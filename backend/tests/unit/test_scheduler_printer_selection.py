"""PrintScheduler printer selection and power-on.

_find_idle_printer_for_model picks which printer a model-targeted queue job
goes to, and explains in waiting_reason why nothing was picked. These tests
drive it with a fake fleet: each printer's connection, state and loaded spools.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app.services.filament_matcher import JobSlot
from backend.app.services.print_scheduler import PrintScheduler


class Fleet:
    """Stands in for printer_manager with per-printer connection and state."""

    def __init__(self):
        self.printers: dict[int, dict] = {}

    def add(self, printer_id, *, connected=True, state="IDLE", trays=(), external=(), plate_clear_pending=False):
        ams = [{"id": "0", "tray": [{"id": str(i), "tray_type": t, "tray_color": c} for i, (t, c) in enumerate(trays)]}]
        vt = [{"id": "254", "tray_type": t, "tray_color": c} for t, c in external]
        self.printers[printer_id] = {
            "connected": connected,
            "status": SimpleNamespace(state=state, raw_data={"ams": ams, "vt_tray": vt}),
            "plate": plate_clear_pending,
        }

    def manager(self):
        pm = MagicMock()
        pm.is_connected.side_effect = lambda pid: self.printers.get(pid, {}).get("connected", False)
        pm.get_status.side_effect = lambda pid: self.printers.get(pid, {}).get("status")
        pm.is_awaiting_plate_clear.side_effect = lambda pid: self.printers.get(pid, {}).get("plate", False)
        return pm


@pytest.fixture
def fleet():
    f = Fleet()
    manager = f.manager()
    with (
        patch("backend.app.services.print_scheduler.printer_manager", manager),
        patch("backend.app.services.filament_match_service.printer_manager", manager),
    ):
        yield f


@pytest.fixture
def scheduler():
    return PrintScheduler()


async def _find(scheduler, db, model="X1C", exclude=(), **kwargs):
    return await scheduler._find_idle_printer_for_model(db, model, set(exclude), **kwargs)


RED = "FF0000FF"
BLUE = "0000FFFF"
RED_PLA = JobSlot(slot_id=1, type="PLA", color="#FF0000", match_finish=False)


class TestFindIdlePrinter:
    async def test_no_printers_of_that_model(self, scheduler, fleet, db_session):
        assert await _find(scheduler, db_session, "H2D") == (None, "No active H2D printers configured")

    async def test_location_filter(self, scheduler, fleet, db_session, printer_factory):
        await printer_factory(name="Shed", location="Shed")
        office = await printer_factory(name="Office", location="Office")
        fleet.add(office.id)

        assert await _find(scheduler, db_session, target_location="Office") == (office.id, None)
        assert await _find(scheduler, db_session, target_location="Loft") == (
            None,
            "No active X1C printers in Loft configured",
        )

    async def test_first_idle_printer_wins(self, scheduler, fleet, db_session, printer_factory):
        busy = await printer_factory(name="Busy")
        idle = await printer_factory(name="Idle")
        fleet.add(busy.id, state="RUNNING")
        fleet.add(idle.id, state="FINISH")

        assert await _find(scheduler, db_session) == (idle.id, None)

    async def test_reasons_list_busy_offline_and_claimed(self, scheduler, fleet, db_session, printer_factory):
        claimed = await printer_factory(name="Claimed")
        busy = await printer_factory(name="Printing")
        offline = await printer_factory(name="Unplugged")
        gated = await printer_factory(name="Dirty plate")
        fleet.add(claimed.id)
        fleet.add(busy.id, state="RUNNING")
        fleet.add(offline.id, connected=False)
        fleet.add(gated.id, plate_clear_pending=True)

        printer_id, reason = await _find(scheduler, db_session, exclude={claimed.id})

        assert printer_id is None
        assert reason == "Busy: Claimed, Printing, Dirty plate | Offline: Unplugged"

    async def test_plate_gate_can_be_bypassed(self, scheduler, fleet, db_session, printer_factory):
        gated = await printer_factory()
        fleet.add(gated.id, plate_clear_pending=True)

        assert await _find(scheduler, db_session, require_plate_clear=False) == (gated.id, None)

    async def test_job_without_slots_has_no_material_constraint(self, scheduler, fleet, db_session, printer_factory):
        empty = await printer_factory(name="Nothing loaded")
        fleet.add(empty.id)

        assert await _find(scheduler, db_session) == (empty.id, None)
        assert await _find(scheduler, db_session, job_slots=[]) == (empty.id, None)

    async def test_every_slot_material_must_be_loaded(self, scheduler, fleet, db_session, printer_factory):
        pla_only = await printer_factory(name="PLA only")
        both = await printer_factory(name="Both")
        fleet.add(pla_only.id, trays=[("PLA", RED)])
        fleet.add(both.id, trays=[("PLA", RED)], external=[("PETG", BLUE)])
        slots = [RED_PLA, JobSlot(slot_id=2, type="PETG", color="#0000FF", match_finish=False)]

        assert await _find(scheduler, db_session, job_slots=slots) == (both.id, None)

    async def test_missing_material_reason(self, scheduler, fleet, db_session, printer_factory):
        printer = await printer_factory(name="P1")
        fleet.add(printer.id, trays=[("PLA", RED)])
        slots = [RED_PLA, JobSlot(slot_id=2, type="PETG", color="#0000FF", match_finish=False)]

        assert await _find(scheduler, db_session, job_slots=slots) == (
            None,
            "Material not available: PETG #0000FF",
        )

    async def test_unknown_status_reads_as_busy(self, scheduler, fleet, db_session, printer_factory):
        printer = await printer_factory(name="P1")
        fleet.add(printer.id)
        fleet.printers[printer.id]["status"] = None

        printer_id, reason = await _find(scheduler, db_session, job_slots=[RED_PLA])

        # No status also means "not idle"; with no tray known, the slot has nothing to match.
        assert (printer_id, reason) == (None, "Material not available: PLA #FF0000")

    async def test_colour_check_requires_the_exact_colour(self, scheduler, fleet, db_session, printer_factory):
        blue = await printer_factory(name="Blue")
        red = await printer_factory(name="Red")
        fleet.add(blue.id, trays=[("PLA", BLUE)])
        fleet.add(red.id, trays=[("PLA", RED)])

        assert await _find(scheduler, db_session, job_slots=[RED_PLA]) == (red.id, None)

    async def test_colour_mismatch_reason(self, scheduler, fleet, db_session, printer_factory):
        blue = await printer_factory(name="Blue")
        fleet.add(blue.id, trays=[("PLA", BLUE)])

        assert await _find(scheduler, db_session, job_slots=[RED_PLA]) == (
            None,
            "Material not available: PLA #FF0000",
        )

    async def test_reason_leaves_out_a_check_that_is_off(self, scheduler, fleet, db_session, printer_factory):
        petg = await printer_factory(name="PETG")
        fleet.add(petg.id, trays=[("PETG", RED)])
        slot = JobSlot(
            slot_id=1, type="PLA", tray_info_idx="GFA01", color="#FF0000", match_finish=False, match_colour=False
        )

        _, reason = await _find(scheduler, db_session, job_slots=[slot])

        assert reason == "Material not available: PLA"

    async def test_reason_lists_every_missing_slot(self, scheduler, fleet, db_session, printer_factory):
        printer = await printer_factory(name="P1")
        fleet.add(printer.id, trays=[("PLA", RED)])
        slots = [
            JobSlot(slot_id=2, type="PETG", color="#0000FF", match_finish=False),
            JobSlot(slot_id=1, type="PLA", color="#00FF00", match_finish=False),
        ]

        _, reason = await _find(scheduler, db_session, job_slots=slots)

        assert reason == "Material not available: PLA #00FF00, PETG #0000FF"

    async def test_dual_nozzle_slots_name_their_nozzle(self, scheduler, fleet, db_session, printer_factory):
        printer = await printer_factory(name="H2D")
        fleet.add(printer.id, trays=[("PLA", RED)])
        slots = [
            JobSlot(slot_id=1, type="PETG", color="#0000FF", nozzle_id=1, match_finish=False, match_colour=False),
            JobSlot(slot_id=2, type="TPU", color="#0000FF", nozzle_id=0, match_finish=False, match_colour=False),
        ]

        _, reason = await _find(scheduler, db_session, job_slots=slots)

        assert reason == "Material not available: PETG (Left Nozzle), TPU (Right Nozzle)"

    async def test_nozzle_is_not_named_with_a_filament_switcher(self, scheduler, fleet, db_session, printer_factory):
        printer = await printer_factory(name="H2C")
        fleet.add(printer.id, trays=[("PLA", RED)])
        fleet.printers[printer.id]["status"].fila_switch = SimpleNamespace(installed=True)
        slot = JobSlot(slot_id=1, type="PETG", color="#0000FF", nozzle_id=1, match_finish=False, match_colour=False)

        _, reason = await _find(scheduler, db_session, job_slots=[slot])

        assert reason == "Material not available: PETG"

    async def test_busy_printer_with_wrong_colour_is_reported_as_a_mismatch(
        self, scheduler, fleet, db_session, printer_factory
    ):
        busy_blue = await printer_factory(name="Busy blue")
        claimed_blue = await printer_factory(name="Claimed blue")
        fleet.add(busy_blue.id, state="RUNNING", trays=[("PLA", BLUE)])
        fleet.add(claimed_blue.id, trays=[("PLA", BLUE)])

        _, reason = await _find(scheduler, db_session, exclude={claimed_blue.id}, job_slots=[RED_PLA])

        assert reason == "Material not available: PLA #FF0000"

    async def test_prefers_busy_message_when_right_colour_is_busy(self, scheduler, fleet, db_session, printer_factory):
        busy_red = await printer_factory(name="Busy red")
        idle_blue = await printer_factory(name="Idle blue")
        fleet.add(busy_red.id, state="RUNNING", trays=[("PLA", RED)])
        fleet.add(idle_blue.id, trays=[("PLA", BLUE)])

        _, reason = await _find(scheduler, db_session, job_slots=[RED_PLA])

        # The job will start by itself once the red printer is free.
        assert reason == "Busy: Busy red"

    async def test_a_clear_tray_does_not_match_a_colour(self, scheduler, fleet, db_session, printer_factory):
        printer = await printer_factory(name="P1")
        fleet.add(printer.id, trays=[("PLA", "00000000")])
        black = JobSlot(slot_id=1, type="PLA", color="#000000", match_finish=False)

        assert (await _find(scheduler, db_session, job_slots=[black]))[0] is None

    async def test_two_slots_need_two_trays(self, scheduler, fleet, db_session, printer_factory):
        one = await printer_factory(name="One tray")
        two = await printer_factory(name="Two trays")
        fleet.add(one.id, trays=[("PLA", RED)])
        fleet.add(two.id, trays=[("PLA", RED), ("PLA", RED)])
        slots = [RED_PLA, JobSlot(slot_id=2, type="PLA", color="#FF0000", match_finish=False)]

        assert await _find(scheduler, db_session, job_slots=slots) == (two.id, None)


class TestPowerOnAndWait:
    @pytest.fixture
    def plug(self):
        return SimpleNamespace(name="Printer plug")

    @pytest.fixture
    def service(self):
        svc = MagicMock()
        svc.get_status = AsyncMock(return_value={"reachable": True, "state": "OFF"})
        svc.turn_on = AsyncMock(return_value=True)
        return svc

    @pytest.fixture
    def env(self, service):
        plugs = MagicMock(get_service_for_plug=AsyncMock(return_value=service))
        pm = MagicMock(connect_printer=AsyncMock(return_value=True))
        with (
            patch("backend.app.services.print_scheduler.smart_plug_manager", plugs),
            patch("backend.app.services.print_scheduler.printer_manager", pm),
            patch("backend.app.services.print_scheduler.asyncio.sleep", AsyncMock()),
        ):
            yield pm

    async def test_turns_plug_on_and_waits_for_connection(
        self, scheduler, service, env, plug, db_session, printer_factory
    ):
        printer = await printer_factory()

        assert await scheduler._power_on_and_wait(plug, printer.id, db_session) is True

        service.turn_on.assert_awaited_once_with(plug)
        assert env.connect_printer.await_args.args[0].id == printer.id

    async def test_plug_already_on_is_not_switched(self, scheduler, service, env, plug, db_session, printer_factory):
        printer = await printer_factory()
        service.get_status.return_value = {"reachable": True, "state": "ON"}

        assert await scheduler._power_on_and_wait(plug, printer.id, db_session) is True
        service.turn_on.assert_not_awaited()

    @pytest.mark.parametrize(
        ("status", "turn_on"),
        [({"reachable": False}, True), ({"reachable": True, "state": "OFF"}, False)],
    )
    async def test_unreachable_or_failed_plug(self, scheduler, service, env, plug, db_session, status, turn_on):
        service.get_status.return_value = status
        service.turn_on.return_value = turn_on

        assert await scheduler._power_on_and_wait(plug, 1, db_session) is False
        env.connect_printer.assert_not_awaited()

    async def test_missing_printer(self, scheduler, env, plug, db_session):
        assert await scheduler._power_on_and_wait(plug, 4242, db_session) is False

    async def test_gives_up_when_printer_never_connects(self, scheduler, env, plug, db_session, printer_factory):
        printer = await printer_factory()
        env.connect_printer.side_effect = [ConnectionError("refused"), False, False, False]
        scheduler._power_on_wait_time = 70
        scheduler._power_on_check_interval = 10

        assert await scheduler._power_on_and_wait(plug, printer.id, db_session) is False
        assert env.connect_printer.await_count == 4
