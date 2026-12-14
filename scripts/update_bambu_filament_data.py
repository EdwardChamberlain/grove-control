"""Regenerate ``backend/app/data/bambu_filaments.json`` from the OrcaSlicer BBL profiles.

    python scripts/update_bambu_filament_data.py

Standard library only. Downloads two things from OrcaSlicer (AGPL-3.0, like Grove Control):

- ``filaments_color_codes.json``: Bambu's colour table (``fila_id``, colour name, RGBA).
- the BBL filament profiles listed in ``BBL.json``: the Bambu Lab preset IDs and names. A profile
  carries ``setting_id`` ("GFSA18_05"); the ``tray_info_idx`` the printer reports is the same ID
  without the "S" and the version suffix ("GFA18").

The output keeps only what Grove uses: English colour names, RGBA values, the colour type and the
preset ID/name pairs of Bambu Lab's own presets. See the ``_meta`` block of the output for the
provenance. After a refresh, run the backend tests: they fail if a colour-table ID has no series
name in ``backend/app/utils/preset_names.py``, and the new name is then added there.
"""

from __future__ import annotations

import json
import re
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

RAW = "https://raw.githubusercontent.com/SoftFever/OrcaSlicer/main/resources/profiles/"
COLOURS_URL = RAW + "BBL/filament/filaments_color_codes.json"
INDEX_URL = RAW + "BBL.json"
COMMIT_API = "https://api.github.com/repos/SoftFever/OrcaSlicer/commits/main"
OUTPUT = Path(__file__).resolve().parent.parent / "backend" / "app" / "data" / "bambu_filaments.json"

# fila_color_type in Orca's file is Chinese: single colour, gradient, multi-colour (split).
COLOUR_TYPES = {"单色": "single", "渐变色": "gradient", "多拼色": "multi"}
SETTING_ID = re.compile(r"^GFS([A-Z]\d{2})(?:_\d+)?$")
RGBA = re.compile(r"^#[0-9a-fA-F]{8}$")


def fetch_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=60) as response:  # noqa: S310 - fixed https URLs above
        return json.load(response)


def upstream_commit() -> str | None:
    """The upstream commit sha, or None when the GitHub API cannot be reached."""
    try:
        return fetch_json(COMMIT_API)["sha"]
    except Exception:
        return None


def colours(raw: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for row in raw["data"]:
        values = [c.upper() for c in row["fila_color"]]
        if not values or not all(RGBA.match(c) for c in values):
            raise ValueError(f"unexpected colour in {row!r}")
        out.setdefault(row["fila_id"], []).append(
            {
                "name": row["fila_color_name"]["en"].strip(),
                "type": COLOUR_TYPES[row["fila_color_type"]],
                "rgba": [c.lstrip("#") for c in values],
            }
        )
    return {fid: sorted(rows, key=lambda r: (r["name"].lower(), r["rgba"])) for fid, rows in sorted(out.items())}


def presets() -> dict[str, str]:
    """Bambu Lab preset ID -> name, from one printer-specific profile of each ``Bambu ...`` preset."""
    first: dict[str, list[str]] = {}
    for entry in fetch_json(INDEX_URL)["filament_list"]:
        name = entry["name"]
        if " @" in name and name.startswith("Bambu "):
            first.setdefault(name.split(" @")[0], []).append(entry["sub_path"])

    def read(item: tuple[str, list[str]]) -> tuple[str, str]:
        base, sub_paths = item
        for sub_path in sub_paths:  # some profiles only inherit and carry no setting_id of their own
            setting_id = fetch_json(RAW + "BBL/" + urllib.parse.quote(sub_path)).get("setting_id")
            if setting_id:
                return base, setting_id
        raise ValueError(f"no setting_id for {base!r}")

    out: dict[str, str] = {}
    with ThreadPoolExecutor(8) as pool:
        for base, setting_id in pool.map(read, first.items()):
            match = SETTING_ID.match(setting_id)
            if not match:
                raise ValueError(f"unexpected setting_id {setting_id!r} for {base!r}")
            out["GF" + match.group(1)] = base
    return dict(sorted(out.items()))


def main() -> int:
    data = {
        "_meta": {
            "description": "Bambu Lab filament colour names and preset names, trimmed from OrcaSlicer.",
            "source": COLOURS_URL,
            "presets_source": INDEX_URL + " and the BBL/filament profiles it lists (setting_id, name)",
            "upstream_commit": upstream_commit(),
            "retrieved": date.today().isoformat(),
            "licence": "AGPL-3.0 (OrcaSlicer, https://github.com/SoftFever/OrcaSlicer); Grove Control is AGPL-3.0 too",
            "trimmed": (
                "English colour names only (other languages and fila_color_code/color_code dropped); "
                "fila_color_type mapped to single/gradient/multi; colours upper-cased as RRGGBBAA without '#'; "
                "presets limited to Bambu Lab's own ('Bambu ...') with the ID derived from setting_id"
            ),
            "refresh": "python scripts/update_bambu_filament_data.py",
        },
        "presets": presets(),
        "colours": colours(fetch_json(COLOURS_URL)),
    }
    OUTPUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {OUTPUT} ({sum(map(len, data['colours'].values()))} colours, {len(data['presets'])} presets)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
