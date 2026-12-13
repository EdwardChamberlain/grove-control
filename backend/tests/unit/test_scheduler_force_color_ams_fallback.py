"""Tests for the AMS mapping built from persisted overrides when the 3MF cannot be read.

Covers ``_match_item`` when ``_get_filament_requirements`` returns nothing (for
example a modern BambuStudio 3MF whose slice_info is missing or unreadable) but
persisted filament overrides are present. The overrides carry no ``tray_info_idx``,
so a slot only matches there when its finish check is off.

Related issue: #1436
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app.services.print_scheduler import PrintScheduler


@pytest.fixture
def scheduler():
    return PrintScheduler()


def _item(overrides_json: str | None, force_color_match: bool = True) -> MagicMock:
    item = MagicMock()
    item.archive_id = 141
    item.library_file_id = None
    item.plate_id = None
    item.filament_overrides = overrides_json
    item.force_color_match = force_color_match
    item.ams_mapping = None
    item.printer_id = 5
    return item


def _status(ams: list[dict], vt_tray: list[dict] | None = None) -> MagicMock:
    raw: dict = {"ams": ams}
    if vt_tray is not None:
        raw["vt_tray"] = vt_tray
    return MagicMock(raw_data=raw, ams_filament_backup=None, fila_switch=None)


def _tray(tray_id: int, tray_type: str, color: str) -> dict:
    return {"id": tray_id, "tray_type": tray_type, "tray_color": color}


async def _match(scheduler, status, item):
    with (
        patch("backend.app.services.print_scheduler.printer_manager") as pm,
        patch.object(scheduler, "_get_filament_requirements", new=AsyncMock(return_value=None)),
        patch.object(scheduler, "_get_bool_setting", new=AsyncMock(return_value=False)),
    ):
        pm.get_status.return_value = status
        return await scheduler._match_item(AsyncMock(), 5, item)


async def test_override_with_colour_check_matches_the_ams_tray(scheduler):
    status = _status([{"id": 0, "tray": [_tray(0, "PLA", "CBC6B8FF")]}])
    item = _item(
        '[{"slot_id": 1, "type": "PLA", "color": "#CBC6B8", "force_color_match": true, "force_finish_match": false}]'
    )

    result = await _match(scheduler, status, item)

    assert result.mapping == [0]
    assert result.reason is None


async def test_colour_that_is_not_loaded_gives_no_tray(scheduler):
    status = _status([{"id": 0, "tray": [_tray(0, "PLA", "FF0000FF")]}])
    item = _item(
        '[{"slot_id": 1, "type": "PLA", "color": "#CBC6B8", "force_color_match": true, "force_finish_match": false}]'
    )

    with patch.object(scheduler, "_material_unavailable_reason", new=AsyncMock(return_value="held")):
        result = await _match(scheduler, status, item)

    assert result.mapping == [-1]
    assert result.reason == "held"


async def test_several_overrides_map_several_slots(scheduler):
    status = _status([{"id": 0, "tray": [_tray(0, "PLA", "CBC6B8FF"), _tray(1, "PETG", "000000FF")]}])
    item = _item(
        '[{"slot_id": 1, "type": "PLA", "color": "#CBC6B8", "force_finish_match": false},'
        ' {"slot_id": 2, "type": "PETG", "color": "#000000", "force_finish_match": false}]'
    )

    assert (await _match(scheduler, status, item)).mapping == [0, 1]


async def test_external_spool_is_matched(scheduler):
    status = _status([], vt_tray=[_tray(254, "TPU", "CBC6B8FF")])
    item = _item('[{"slot_id": 1, "type": "TPU", "color": "#CBC6B8", "force_finish_match": false}]')

    assert (await _match(scheduler, status, item)).mapping == [254]


async def test_finish_check_cannot_pass_without_a_tray_info_idx(scheduler):
    """Neither side may be empty for the finish check, and these overrides carry no idx."""
    status = _status([{"id": 0, "tray": [{**_tray(0, "PLA", "CBC6B8FF"), "tray_info_idx": "GFA00"}]}])
    item = _item('[{"slot_id": 1, "type": "PLA", "color": "#CBC6B8", "force_color_match": true}]')

    with patch.object(scheduler, "_material_unavailable_reason", new=AsyncMock(return_value="held")):
        result = await _match(scheduler, status, item)

    assert result.mapping == [-1]
    assert result.reason == "held"


async def test_unforced_override_keeps_the_material_and_ignores_colour(scheduler):
    status = _status([{"id": 0, "tray": [_tray(0, "PLA", "CBC6B8FF")]}])
    item = _item('[{"slot_id": 1, "type": "PLA", "color": "#000000", "force_color_match": false}]')

    assert (await _match(scheduler, status, item)).mapping == [0]


async def test_no_overrides_and_no_3mf_means_nothing_to_match(scheduler):
    status = _status([{"id": 0, "tray": [_tray(0, "PLA", "CBC6B8FF")]}])

    result = await _match(scheduler, status, _item(None))

    assert result.mapping is None
    assert result.reason is None


async def test_unavailable_printer_status_gives_no_mapping(scheduler):
    item = _item('[{"slot_id": 1, "type": "PLA", "color": "#CBC6B8"}]')

    result = await _match(scheduler, None, item)

    assert result.mapping is None
    assert result.reason is None
