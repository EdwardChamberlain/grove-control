"""Regenerate ``backend/app/data/bambu_filaments.json`` from the OrcaSlicer BBL profiles.

    python scripts/update_bambu_filament_data.py

Standard library only. Downloads two things from OrcaSlicer (AGPL-3.0, like Grove Control):

- ``filaments_color_codes.json``: Bambu's colour table (``fila_id``, colour name, RGBA).
- the BBL filament profiles listed in ``BBL.json``: the Bambu Lab preset IDs and names (the ID is voted
  by majority over all of a preset's profiles, because Orca has stray ones; a tie exits non-zero). A profile
  carries ``setting_id`` ("GFSA18_05"); the ``tray_info_idx`` the printer reports is the same ID
  without the "S" and the version suffix ("GFA18").

The output keeps only what Grove uses: English colour names, RGBA values, the colour type and the
preset ID/name pairs of Bambu Lab's own presets. See the ``_meta`` block of the output for the
provenance. Grove's own corrections live in ``backend/app/data/filament_corrections.json``, which this script
never writes; it prints a warning for each correction that upstream now contains or contradicts, so it can
be retired. After a refresh, run the backend tests: they fail if a colour-table ID has no series name (add a
preset correction for it).
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend.app.utils import filament_data  # noqa: E402 - needs the repo root on the path

RAW = "https://raw.githubusercontent.com/SoftFever/OrcaSlicer/main/resources/profiles/"
COLOURS_URL = RAW + "BBL/filament/filaments_color_codes.json"
INDEX_URL = RAW + "BBL.json"
COMMIT_API = "https://api.github.com/repos/SoftFever/OrcaSlicer/commits/main"
OUTPUT = Path(__file__).resolve().parent.parent / "backend" / "app" / "data" / "bambu_filaments.json"

# fila_color_type in Orca's file is Chinese: single colour, gradient, multi-colour (split).
COLOUR_TYPES = {"单色": "single", "渐变色": "gradient", "多拼色": "multi"}
SETTING_ID = re.compile(r"^GFS([A-Z]\d{2})(?:_\d+)?$")
RGBA = re.compile(r"^#[0-9a-fA-F]{8}$")


def fetch_bytes(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:  # noqa: S310 - fixed https URLs above
        return response.read()


def fetch_json(url: str) -> dict:
    return json.loads(fetch_bytes(url))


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


def vote(base: str, setting_ids: list[str]) -> tuple[str, list[str]]:
    """The preset ID of ``base`` by majority vote over its profiles' ``setting_id``s, and any warnings.

    Orca has stray profiles whose ``setting_id`` belongs to another preset, so the first one listed is
    not trusted. A disagreement is a warning; a tie for first place raises ``ValueError``.
    """
    counts: Counter[str] = Counter()
    for setting_id in setting_ids:
        match = SETTING_ID.match(setting_id)
        if not match:
            raise ValueError(f"unexpected setting_id {setting_id!r} for {base!r}")
        counts["GF" + match.group(1)] += 1
    if not counts:
        raise ValueError(f"no setting_id for {base!r}")
    ranked = counts.most_common()
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        raise ValueError(f"tie between {dict(counts)} for {base!r}; decide by hand")
    warnings = [f"{base!r}: {dict(counts)}; using {ranked[0][0]}"] if len(ranked) > 1 else []
    return ranked[0][0], warnings


def presets() -> dict[str, str]:
    """Bambu Lab preset ID -> name, voting over every profile of each ``Bambu ...`` preset."""
    paths: dict[str, list[str]] = {}
    for entry in fetch_json(INDEX_URL)["filament_list"]:
        name = entry["name"]
        if " @" in name and name.startswith("Bambu "):
            paths.setdefault(name.split(" @")[0], []).append(entry["sub_path"])

    def read(sub_path: str) -> str | None:  # profiles that only inherit carry no setting_id of their own
        return fetch_json(RAW + "BBL/" + urllib.parse.quote(sub_path)).get("setting_id")

    out: dict[str, str] = {}
    with ThreadPoolExecutor(16) as pool:
        for base, sub_paths in paths.items():
            series, warnings = vote(base, [i for i in pool.map(read, sub_paths) if i])
            for warning in warnings:
                print("warning: setting_id disagreement", warning, file=sys.stderr)
            if series in out:
                raise ValueError(f"{series} is claimed by both {out[series]!r} and {base!r}")
            out[series] = base
    return dict(sorted(out.items()))


def main() -> int:
    colours_bytes = fetch_bytes(COLOURS_URL)
    try:
        preset_names = presets()
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    data = {
        "_meta": {
            "description": "Bambu Lab filament colour names and preset names, trimmed from OrcaSlicer.",
            "source": COLOURS_URL,
            "presets_source": INDEX_URL + " and the BBL/filament profiles it lists (setting_id, name)",
            "source_sha256": hashlib.sha256(colours_bytes).hexdigest(),
            "upstream_commit": upstream_commit(),
            "retrieved": date.today().isoformat(),
            "licence": "AGPL-3.0 (OrcaSlicer, https://github.com/SoftFever/OrcaSlicer); Grove Control is AGPL-3.0 too",
            "trimmed": (
                "English colour names only (other languages and fila_color_code/color_code dropped); "
                "fila_color_type mapped to single/gradient/multi; colours upper-cased as RRGGBBAA without '#'; "
                "presets limited to Bambu Lab's own ('Bambu ...') with the ID derived from setting_id by majority vote over each preset's profiles"
            ),
            "refresh": "python scripts/update_bambu_filament_data.py",
        },
        "presets": preset_names,
        "colours": colours(json.loads(colours_bytes)),
    }
    OUTPUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    corrections = json.loads(filament_data.CORRECTIONS_FILE.read_text(encoding="utf-8"))
    for warning in filament_data.correction_warnings(data, corrections):
        print("warning:", warning, file=sys.stderr)
    print(f"wrote {OUTPUT} ({sum(map(len, data['colours'].values()))} colours, {len(data['presets'])} presets)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
