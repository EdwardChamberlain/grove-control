"""Unit tests for `extract_filament_requirements` (#1188).

The helper is the parser the scheduler used to own and the VP queue-mode
write path now also uses. Pin the contract end-to-end so a refactor of one
caller can't silently break the other.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from backend.app.services.filament_requirements import (
    build_queue_filament_overrides,
    extract_filament_requirements,
    overrides_for_plate,
)


def _make_3mf(
    file_path: Path,
    *,
    plates: list[tuple[int, list[dict]]] | None = None,
    flat_filaments: list[dict] | None = None,
) -> None:
    """Build a minimal 3MF zip. Either ``plates`` (list of
    ``(plate_index, filaments)``) or ``flat_filaments`` (no plate wrapper)
    drives the slice_info.config shape."""

    def _filament_xml(filaments: list[dict]) -> str:
        return "".join(
            f'<filament id="{f["id"]}" type="{f["type"]}" color="{f["color"]}" '
            f'used_g="{f["used_g"]}" tray_info_idx="{f.get("tray_info_idx", "")}"/>'
            for f in filaments
        )

    if plates is not None:
        plate_xml = "".join(
            f'<plate><metadata key="index" value="{idx}"/>{_filament_xml(fs)}</plate>' for idx, fs in plates
        )
        body = plate_xml
    elif flat_filaments is not None:
        body = _filament_xml(flat_filaments)
    else:
        body = ""
    config = f'<?xml version="1.0" encoding="utf-8"?><config>{body}</config>'
    with zipfile.ZipFile(file_path, "w") as zf:
        zf.writestr("Metadata/slice_info.config", config)


class TestExtractFilamentRequirements:
    def test_returns_per_slot_dicts_for_plate(self, tmp_path: Path):
        f = tmp_path / "model.3mf"
        _make_3mf(
            f,
            plates=[
                (
                    1,
                    [
                        {"id": "1", "type": "PLA", "color": "#FFFFFF", "used_g": "12.5"},
                        {"id": "2", "type": "PETG", "color": "#000000", "used_g": "4.2"},
                    ],
                )
            ],
        )
        out = extract_filament_requirements(f, plate_id=1)
        assert out == [
            {"slot_id": 1, "type": "PLA", "color": "#FFFFFF", "tray_info_idx": "", "used_grams": 12.5},
            {"slot_id": 2, "type": "PETG", "color": "#000000", "tray_info_idx": "", "used_grams": 4.2},
        ]

    def test_skips_zero_use_filaments(self, tmp_path: Path):
        """Slot present in slice_info.config but `used_g <= 0` means the
        plate doesn't actually consume that filament — must not show up."""
        f = tmp_path / "model.3mf"
        _make_3mf(
            f,
            plates=[
                (
                    1,
                    [
                        {"id": "1", "type": "PLA", "color": "#FFFFFF", "used_g": "10.0"},
                        {"id": "2", "type": "ABS", "color": "#FF0000", "used_g": "0"},
                        {"id": "3", "type": "PETG", "color": "#00FF00", "used_g": "-1"},
                    ],
                )
            ],
        )
        out = extract_filament_requirements(f, plate_id=1)
        assert [r["slot_id"] for r in out] == [1]

    def test_filters_to_requested_plate(self, tmp_path: Path):
        f = tmp_path / "multi.3mf"
        _make_3mf(
            f,
            plates=[
                (1, [{"id": "1", "type": "PLA", "color": "#FFF", "used_g": "5"}]),
                (2, [{"id": "1", "type": "PETG", "color": "#000", "used_g": "5"}]),
            ],
        )
        assert extract_filament_requirements(f, plate_id=1)[0]["type"] == "PLA"
        assert extract_filament_requirements(f, plate_id=2)[0]["type"] == "PETG"

    @pytest.mark.parametrize("plate_id", [None, 1])
    def test_plate_less_slice_info_has_no_requirements(self, tmp_path: Path, plate_id):
        """A slice_info.config with <filament> directly under the root (not written by a
        current slicer) is not parsed: the file has no usable filament metadata."""
        f = tmp_path / "flat.3mf"
        _make_3mf(
            f,
            flat_filaments=[{"id": "1", "type": "PLA", "color": "#FFF", "used_g": "5"}],
        )
        assert extract_filament_requirements(f, plate_id=plate_id) == []

    def test_no_plate_id_collects_from_all_plates(self, tmp_path: Path):
        """Modern BambuStudio wraps filaments inside <plate> elements.  When
        plate_id=None, every plate's filaments must be returned (deduplicated)."""
        f = tmp_path / "multi.3mf"
        _make_3mf(
            f,
            plates=[
                (1, [{"id": "1", "type": "PLA", "color": "#FFFFFF", "used_g": "5"}]),
                (2, [{"id": "2", "type": "PETG", "color": "#000000", "used_g": "3"}]),
            ],
        )
        out = extract_filament_requirements(f, plate_id=None)
        assert len(out) == 2
        slot_ids = [r["slot_id"] for r in out]
        assert 1 in slot_ids
        assert 2 in slot_ids

    def test_no_plate_id_deduplicates_shared_slots(self, tmp_path: Path):
        """Same slot_id on multiple plates keeps only the entry with the
        highest used_grams (the plate that actually consumes more)."""
        f = tmp_path / "shared.3mf"
        _make_3mf(
            f,
            plates=[
                (1, [{"id": "1", "type": "PLA", "color": "#FFFFFF", "used_g": "5"}]),
                (2, [{"id": "1", "type": "PLA", "color": "#FFFFFF", "used_g": "8"}]),
            ],
        )
        out = extract_filament_requirements(f, plate_id=None)
        assert len(out) == 1
        assert out[0]["slot_id"] == 1
        assert out[0]["used_grams"] == 8.0

    def test_no_plate_id_single_plate_modern_format(self, tmp_path: Path):
        """Single-plate 3MF using modern <plate> wrapping is parsed correctly
        when plate_id=None — this is the common queue scenario where no specific
        plate is targeted."""
        f = tmp_path / "single.3mf"
        _make_3mf(
            f,
            plates=[(1, [{"id": "1", "type": "PLA", "color": "#CBC6B8", "used_g": "0.12"}])],
        )
        out = extract_filament_requirements(f, plate_id=None)
        assert len(out) == 1
        assert out[0]["slot_id"] == 1
        assert out[0]["type"] == "PLA"
        assert out[0]["color"] == "#CBC6B8"

    def test_returns_empty_list_for_unparseable_file(self, tmp_path: Path):
        f = tmp_path / "bad.3mf"
        f.write_bytes(b"not a zip")
        assert extract_filament_requirements(f, plate_id=1) == []

    def test_returns_empty_list_for_missing_file(self, tmp_path: Path):
        assert extract_filament_requirements(tmp_path / "nope.3mf", plate_id=1) == []

    def test_returns_empty_list_when_slice_info_missing(self, tmp_path: Path):
        """3MF without `Metadata/slice_info.config` (e.g. a model-only
        export) must degrade gracefully."""
        f = tmp_path / "no-config.3mf"
        with zipfile.ZipFile(f, "w") as zf:
            zf.writestr("3D/3dmodel.model", "<model/>")
        assert extract_filament_requirements(f, plate_id=1) == []

    def test_results_are_sorted_by_slot_id(self, tmp_path: Path):
        f = tmp_path / "unordered.3mf"
        _make_3mf(
            f,
            plates=[
                (
                    1,
                    [
                        {"id": "3", "type": "PLA", "color": "#FFF", "used_g": "1"},
                        {"id": "1", "type": "PLA", "color": "#000", "used_g": "1"},
                        {"id": "2", "type": "PLA", "color": "#F00", "used_g": "1"},
                    ],
                )
            ],
        )
        out = extract_filament_requirements(f, plate_id=1)
        assert [r["slot_id"] for r in out] == [1, 2, 3]


class TestBuildQueueFilamentOverrides:
    requirements = [
        {"slot_id": 1, "type": "PLA", "color": "#FF0000"},
        {"slot_id": 2, "type": "PETG", "color": "#000000"},
    ]

    def test_defaults_every_source_slot_to_force_colour(self):
        assert build_queue_filament_overrides(self.requirements) == [
            {"slot_id": 1, "type": "PLA", "color": "#FF0000", "force_color_match": True, "force_series_match": True},
            {"slot_id": 2, "type": "PETG", "color": "#000000", "force_color_match": True, "force_series_match": True},
        ]

    def test_a_false_default_switches_both_checks_off_for_unset_slots(self):
        assert build_queue_filament_overrides(self.requirements, default_match=False) == [
            {"slot_id": 1, "type": "PLA", "color": "#FF0000", "force_color_match": False, "force_series_match": False},
            {"slot_id": 2, "type": "PETG", "color": "#000000", "force_color_match": False, "force_series_match": False},
        ]

    def test_explicit_per_slot_false_wins_over_safe_default(self):
        overrides = [{"slot_id": 1, "type": "PLA", "color": "#00FF00", "force_color_match": False}]
        assert build_queue_filament_overrides(self.requirements, overrides) == [
            {"slot_id": 1, "type": "PLA", "color": "#00FF00", "force_color_match": False, "force_series_match": True},
            {"slot_id": 2, "type": "PETG", "color": "#000000", "force_color_match": True, "force_series_match": True},
        ]

    @pytest.mark.parametrize("invalid_value", [None, 0, 1, "false", "true", "", []])
    def test_rejects_non_boolean_per_slot_preference(self, invalid_value):
        overrides = [
            {
                "slot_id": 1,
                "type": "PLA",
                "color": "#00FF00",
                "force_color_match": invalid_value,
            }
        ]

        with pytest.raises(ValueError, match="force_color_match must be a boolean"):
            build_queue_filament_overrides(self.requirements, overrides)

    def test_each_flag_is_its_own_and_an_unset_one_takes_the_default(self):
        overrides = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "force_color_match": False}]

        on = build_queue_filament_overrides(self.requirements, overrides)
        off = build_queue_filament_overrides(self.requirements, overrides, default_match=False)

        assert [(o["force_color_match"], o["force_series_match"]) for o in on] == [(False, True), (True, True)]
        assert [(o["force_color_match"], o["force_series_match"]) for o in off] == [(False, False), (False, False)]

    def test_explicit_finish_flag_wins_over_colour_flag(self):
        overrides = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "force_series_match": False}]
        result = build_queue_filament_overrides(self.requirements, overrides)

        assert [(o["force_color_match"], o["force_series_match"]) for o in result] == [(True, False), (True, True)]

    @pytest.mark.parametrize("invalid_value", [None, 0, 1, "false", "true", "", []])
    def test_rejects_non_boolean_finish_preference(self, invalid_value):
        overrides = [{"slot_id": 1, "type": "PLA", "color": "#00FF00", "force_series_match": invalid_value}]

        with pytest.raises(ValueError, match="force_series_match must be a boolean"):
            build_queue_filament_overrides(self.requirements, overrides)

    def test_pinned_tray_is_persisted_for_the_slot_only(self):
        overrides = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "pinned_tray_id": 4}]
        result = build_queue_filament_overrides(self.requirements, overrides)

        assert [o.get("pinned_tray_id") for o in result] == [4, None]
        assert "pinned_tray_id" not in result[1]

    @pytest.mark.parametrize("invalid_value", [True, False, "4", 1.5, -1, [], {}])
    def test_rejects_a_pinned_tray_that_is_not_a_non_negative_integer(self, invalid_value):
        overrides = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "pinned_tray_id": invalid_value}]

        with pytest.raises(ValueError, match="pinned_tray_id must be a non-negative integer"):
            build_queue_filament_overrides(self.requirements, overrides)

    def test_a_catalogue_series_is_persisted_for_the_slot(self):
        overrides = [{"slot_id": 1, "type": "PLA", "color": "#C12E1F", "tray_info_idx": "GFA01"}]

        resolved = build_queue_filament_overrides(self.requirements, overrides)

        assert resolved[0]["tray_info_idx"] == "GFA01"
        assert "tray_info_idx" not in resolved[1]

    def test_a_series_the_catalogue_does_not_list_is_kept(self):
        overrides = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "tray_info_idx": "PFUS1234"}]

        assert build_queue_filament_overrides(self.requirements, overrides)[0]["tray_info_idx"] == "PFUS1234"

    @pytest.mark.parametrize("value", ["", "  "])
    def test_a_chosen_filament_with_no_series_is_persisted_as_one(self, value):
        overrides = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "tray_info_idx": value}]

        assert build_queue_filament_overrides(self.requirements, overrides)[0]["tray_info_idx"] == ""

    @pytest.mark.parametrize("invalid_value", [5, ["GFA01"]])
    def test_rejects_a_series_that_is_not_a_string(self, invalid_value):
        overrides = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "tray_info_idx": invalid_value}]

        with pytest.raises(ValueError, match="tray_info_idx must be a string"):
            build_queue_filament_overrides(self.requirements, overrides)

    @pytest.mark.parametrize(
        ("filament_type", "series_id"),
        [
            ("PLA", "GFG99"),  # a preset the picker does not list
            ("PLA", "GFG00 "),
            ("PETG", "GFS02"),  # support for PLA
            ("PLA", "GFS06"),  # support for ABS
        ],
    )
    def test_rejects_a_known_preset_of_another_material(self, filament_type, series_id):
        overrides = [{"slot_id": 1, "type": filament_type, "color": "#FF0000", "tray_info_idx": series_id}]

        with pytest.raises(ValueError, match=f"is not a {filament_type} series"):
            build_queue_filament_overrides([{"slot_id": 1, "type": filament_type, "color": "#FF0000"}], overrides)

    @pytest.mark.parametrize(
        ("filament_type", "series_id"),
        [
            ("PA-S", "GFS03"),
            ("PLA-GF", "GFL99"),
            ("PLA-AERO", "GFL99"),
            ("ABS-GF", "GFB99"),
            ("ASA-CF", "GFB98"),
            ("PA6-CF", "GFN98"),
            ("PA6-GF", "GFN99"),
            ("PLA-S", "GFS02"),
            ("PLA", "GFL99"),
            ("PLA", "GFS05"),
            ("PETG", "GFS05"),
            ("PA-CF", "GFN98"),
            ("PLA", "GFS00"),
        ],
    )
    def test_keeps_a_preset_that_is_for_the_slots_material(self, filament_type, series_id):
        overrides = [{"slot_id": 1, "type": filament_type, "color": "#FF0000", "tray_info_idx": f" {series_id} "}]

        result = build_queue_filament_overrides([{"slot_id": 1, "type": filament_type, "color": "#FF0000"}], overrides)

        assert result[0]["tray_info_idx"] == series_id

    def test_rejects_a_series_of_another_material(self):
        overrides = [{"slot_id": 1, "type": "PLA", "color": "#FF0000", "tray_info_idx": "GFG00"}]

        with pytest.raises(ValueError, match="is not a PLA series"):
            build_queue_filament_overrides(self.requirements, overrides)

    def test_rejects_cross_material_override(self):
        overrides = [{"slot_id": 1, "type": "ABS", "color": "#FFFFFF"}]

        with pytest.raises(ValueError, match="cannot change material family from PLA to ABS"):
            build_queue_filament_overrides(self.requirements, overrides)

    def test_rejects_override_without_sliced_metadata(self):
        overrides = [{"slot_id": 1, "type": "PLA", "color": "#FFFFFF"}]

        with pytest.raises(ValueError, match="without sliced material metadata"):
            build_queue_filament_overrides([], overrides)

    def test_allows_override_within_compatible_material_family(self):
        requirements = [{"slot_id": 1, "type": "PAHT-CF", "color": "#000000"}]
        overrides = [{"slot_id": 1, "type": "PA12-CF", "color": "#333333"}]

        assert build_queue_filament_overrides(requirements, overrides) == [
            {"slot_id": 1, "type": "PA12-CF", "color": "#333333", "force_color_match": True, "force_series_match": True}
        ]


class TestOverridesForPlate:
    """Slot ids are global across plates; a shared override list must be narrowed (#464)."""

    def _file(self, tmp_path: Path) -> Path:
        path = tmp_path / "multi.3mf"

        def fil(i, color):
            return {"id": i, "type": "PLA", "color": color, "used_g": "5"}

        _make_3mf(
            path,
            plates=[
                (1, [fil(1, "#042F56"), fil(2, "#FFFFFF")]),
                (2, [fil(3, "#BB3D43"), fil(4, "#000000")]),
                (3, [fil(4, "#000000"), fil(5, "#9B9EA0")]),
                (4, []),
            ],
        )
        return path

    def _shared(self, slots):
        return [{"slot_id": s, "type": "PLA", "color": "#123456"} for s in slots]

    @staticmethod
    def _slots(overrides):
        return [o["slot_id"] for o in overrides]

    def test_drops_slots_used_only_by_other_plates(self, tmp_path: Path):
        path = self._file(tmp_path)
        plate_reqs = extract_filament_requirements(path, 1)

        narrowed = overrides_for_plate(
            self._shared([1, 2, 3, 4, 5]), path, 1, plate_requirements=plate_reqs, keep_unknown=True
        )

        assert self._slots(build_queue_filament_overrides(plate_reqs, narrowed)) == [1, 2]

    def test_keeps_slot_shared_between_plates(self, tmp_path: Path):
        path = self._file(tmp_path)

        assert self._slots(overrides_for_plate(self._shared([1, 4, 5]), path, 3)) == [4, 5]

    def test_keep_unknown_lets_validation_reject_slot_unknown_to_file(self, tmp_path: Path):
        path = self._file(tmp_path)
        plate_reqs = extract_filament_requirements(path, 1)

        narrowed = overrides_for_plate(self._shared([1, 9]), path, 1, plate_requirements=plate_reqs, keep_unknown=True)

        with pytest.raises(ValueError, match="unknown sliced filament slot"):
            build_queue_filament_overrides(plate_reqs, narrowed)

    def test_default_drops_slot_unknown_to_file(self, tmp_path: Path):
        path = self._file(tmp_path)

        assert self._slots(overrides_for_plate(self._shared([1, 9, 3]), path, 1)) == [1]

    def test_plate_without_filaments_drops_every_known_slot(self, tmp_path: Path):
        path = self._file(tmp_path)

        assert overrides_for_plate(self._shared([1, 3]), path, 4, keep_unknown=True) == []

    @pytest.mark.parametrize("odd", [None, "2", 1.5, float("inf"), 2**80])
    def test_non_integer_or_unknown_slot_ids_never_raise(self, tmp_path: Path, odd):
        path = self._file(tmp_path)
        override = {"slot_id": odd, "type": "PLA", "color": "#123456"}

        narrowed = overrides_for_plate([override, *self._shared([3])], path, 1, keep_unknown=True)

        # Slot 3 belongs to another plate and goes; anything not an int, or
        # unknown to the file, is left for build_queue_filament_overrides.
        assert narrowed == [override]

    def test_missing_slot_id_is_kept_for_validation(self, tmp_path: Path):
        path = self._file(tmp_path)
        broken = {"type": "PLA", "color": "#123456"}

        assert overrides_for_plate([broken, *self._shared([3])], path, 1) == [broken]

    def test_does_not_reparse_file_when_every_slot_belongs_to_plate(self, tmp_path: Path, monkeypatch):
        path = self._file(tmp_path)
        plate_reqs = extract_filament_requirements(path, 1)
        shared = self._shared([1, 2])

        def fail(*_args, **_kwargs):
            raise AssertionError("file should not be parsed again")

        monkeypatch.setattr("backend.app.services.filament_requirements.extract_filament_requirements", fail)

        assert overrides_for_plate(shared, path, 1, plate_requirements=plate_reqs) is shared

    def test_passthrough_without_plate_overrides_or_file(self, tmp_path: Path):
        path = self._file(tmp_path)
        shared = self._shared([3])

        assert overrides_for_plate(None, path, 1) is None
        assert overrides_for_plate(shared, path, None) is shared
        assert overrides_for_plate(shared, None, 1) is shared
        assert overrides_for_plate(shared, tmp_path / "missing.3mf", 1) is shared
