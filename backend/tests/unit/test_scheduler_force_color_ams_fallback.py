"""Tests for the AMS mapping built from persisted overrides when the 3MF cannot be read.

Covers ``assign_trays`` when ``job_requirements`` returns nothing (for
example a modern BambuStudio 3MF whose slice_info is missing or unreadable) but
persisted filament overrides are present. The overrides carry no ``tray_info_idx``,
so a slot only matches there when its finish check is off.

Related issue: #1436
"""

from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest

from backend.app.services import filament_match_service
from backend.app.services.filament_match_service import REQUIREMENTS_UNAVAILABLE, assign_trays, job_slots


def _item(overrides_json: str | None) -> MagicMock:
    item = MagicMock()
    item.archive_id = 141
    item.library_file_id = None
    item.plate_id = None
    item.filament_overrides = overrides_json
    item.printer_id = 5
    return item


def _status(ams: list[dict], vt_tray: list[dict] | None = None) -> MagicMock:
    raw: dict = {"ams": ams}
    if vt_tray is not None:
        raw["vt_tray"] = vt_tray
    return MagicMock(raw_data=raw, ams_filament_backup=None, fila_switch=None)


def _tray(tray_id: int, tray_type: str, color: str) -> dict:
    return {"id": tray_id, "tray_type": tray_type, "tray_color": color}


async def _match(status, item):
    """What dispatch would assign: ``(ams_mapping, hold reason)``."""
    with (
        patch.object(filament_match_service, "printer_manager") as pm,
        patch.object(filament_match_service, "job_requirements", new=AsyncMock(return_value=None)),
        patch.object(filament_match_service, "_prefer_lowest_enabled", new=AsyncMock(return_value=False)),
        patch.object(filament_match_service, "fit_reason", new=Mock(return_value="held")),
    ):
        pm.get_status.return_value = status
        slots = await job_slots(
            AsyncMock(),
            archive_id=item.archive_id,
            library_file_id=item.library_file_id,
            plate_id=item.plate_id,
            filament_overrides=item.filament_overrides,
        )
        return await assign_trays(AsyncMock(), 5, slots)


async def test_override_with_colour_check_matches_the_ams_tray():
    status = _status([{"id": 0, "tray": [_tray(0, "PLA", "CBC6B8FF")]}])
    item = _item(
        '[{"slot_id": 1, "type": "PLA", "color": "#CBC6B8", "force_color_match": true, "force_series_match": false}]'
    )

    assert await _match(status, item) == ([0], None)


async def test_colour_that_is_not_loaded_gives_no_tray():
    status = _status([{"id": 0, "tray": [_tray(0, "PLA", "FF0000FF")]}])
    item = _item(
        '[{"slot_id": 1, "type": "PLA", "color": "#CBC6B8", "force_color_match": true, "force_series_match": false}]'
    )

    assert await _match(status, item) == (None, "held")


async def test_several_overrides_map_several_slots():
    status = _status([{"id": 0, "tray": [_tray(0, "PLA", "CBC6B8FF"), _tray(1, "PETG", "000000FF")]}])
    item = _item(
        '[{"slot_id": 1, "type": "PLA", "color": "#CBC6B8", "force_series_match": false},'
        ' {"slot_id": 2, "type": "PETG", "color": "#000000", "force_series_match": false}]'
    )

    assert await _match(status, item) == ([0, 1], None)


async def test_external_spool_is_matched():
    status = _status([], vt_tray=[_tray(254, "TPU", "CBC6B8FF")])
    item = _item('[{"slot_id": 1, "type": "TPU", "color": "#CBC6B8", "force_series_match": false}]')

    assert await _match(status, item) == ([254], None)


async def test_finish_check_cannot_pass_without_a_tray_info_idx():
    """Neither side may be empty for the finish check, and these overrides carry no idx."""
    status = _status([{"id": 0, "tray": [{**_tray(0, "PLA", "CBC6B8FF"), "tray_info_idx": "GFA00"}]}])
    item = _item('[{"slot_id": 1, "type": "PLA", "color": "#CBC6B8", "force_color_match": true}]')

    assert await _match(status, item) == (None, "held")


async def test_unforced_override_keeps_the_material_and_ignores_colour():
    status = _status([{"id": 0, "tray": [_tray(0, "PLA", "CBC6B8FF")]}])
    item = _item(
        '[{"slot_id": 1, "type": "PLA", "color": "#000000", "force_color_match": false, "force_series_match": false}]'
    )

    assert await _match(status, item) == ([0], None)


async def test_no_overrides_and_no_3mf_is_held_as_unverifiable():
    status = _status([{"id": 0, "tray": [_tray(0, "PLA", "CBC6B8FF")]}])

    assert await _match(status, _item(None)) == (None, REQUIREMENTS_UNAVAILABLE)


async def test_unavailable_printer_status_gives_no_mapping():
    item = _item('[{"slot_id": 1, "type": "PLA", "color": "#CBC6B8"}]')

    assert await _match(None, item) == (None, "Printer status unavailable")
