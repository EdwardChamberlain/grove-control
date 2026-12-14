"""Tests for the AMS Filament Backup gate on prefer_lowest sort (#1766).

The reporter set ``prefer_lowest_filament=True`` but the printer kept picking
the first matching spool. Root cause: without the printer's AMS Filament
Backup enabled, switching to the second spool is impossible — so sorting
toward the lowest leaves the print at risk. The gate coerces prefer_lowest
to False whenever the printer reports backup OFF, with None (unknown / A1
family) preserving today's behaviour.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app.services import filament_match_service
from backend.app.services.filament_match_service import match_job
from backend.app.services.filament_matcher import JobSlot


def _patch_status(backup):
    """Patch ``printer_manager.get_status`` to return a stub PrinterState whose
    ``ams_filament_backup`` is the requested tri-state value."""
    return patch(
        "backend.app.services.filament_match_service.printer_manager.get_status",
        return_value=SimpleNamespace(ams_filament_backup=backup, raw_data={}),
    )


async def _run_with_backup(backup_state, prefer_lowest_setting):
    """Drive ``match_job`` past the gate point and return whether the matcher was
    handed a prefer-lowest ordering."""
    db = MagicMock()
    slots = [JobSlot(slot_id=1, type="PLA", color="#000000", match_finish=False)]
    loaded = [
        {
            "ams_id": 0,
            "tray_id": 0,
            "global_tray_id": 0,
            "is_external": False,
            "type": "PLA",
            "color": "#000000",
            "tray_info_idx": "",
        },
    ]

    captured: dict = {}

    def _capture_match(slots_, trays, *, pins=None, fts_installed=False, prefer_key=None):
        captured["prefer_lowest"] = prefer_key is not None
        return []

    with (
        _patch_status(backup_state),
        patch.object(filament_match_service, "build_loaded_trays", return_value=loaded),
        patch.object(
            filament_match_service, "_prefer_lowest_enabled", new=AsyncMock(return_value=prefer_lowest_setting)
        ),
        patch.object(filament_match_service, "build_inventory_remain_overrides", new=AsyncMock(return_value={})),
        patch.object(filament_match_service, "match_slots", side_effect=_capture_match),
    ):
        await match_job(db, 1, slots)

    return captured.get("prefer_lowest")


class TestPreferLowestBackupGate:
    @pytest.mark.asyncio
    async def test_backup_off_disables_prefer_lowest(self):
        # User setting ON but printer reports backup OFF — gate must coerce.
        # This is the #1766 fix: previously the sort applied and picked the
        # near-empty spool, leaving the print to fail mid-job.
        out = await _run_with_backup(backup_state=False, prefer_lowest_setting=True)
        assert out is False

    @pytest.mark.asyncio
    async def test_backup_on_preserves_prefer_lowest(self):
        # Backup ON — sort applies as the user intended.
        out = await _run_with_backup(backup_state=True, prefer_lowest_setting=True)
        assert out is True

    @pytest.mark.asyncio
    async def test_backup_unknown_preserves_prefer_lowest(self):
        # None = unknown / unsupported (A1 family). Must NOT be treated as OFF
        # — that would regress A1 users who currently get the sort applied.
        out = await _run_with_backup(backup_state=None, prefer_lowest_setting=True)
        assert out is True

    @pytest.mark.asyncio
    async def test_user_setting_off_short_circuits(self):
        # User setting OFF — backup state is irrelevant; sort never applies.
        out = await _run_with_backup(backup_state=True, prefer_lowest_setting=False)
        assert out is False
