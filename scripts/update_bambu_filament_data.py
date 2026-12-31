"""Regenerate ``backend/app/data/bambu_filaments.json`` from the upstream Bambu filament profiles.

    python scripts/update_bambu_filament_data.py

Standard library only. The upstream is an ordered list of sources (``SOURCES`` below). The first source
wins; each later one only adds series and colour rows the earlier ones lack, and any conflict (another
name for the same series ID, or for the same colour of a series) prints a warning and keeps the earlier
value. It ships with one source, Bambu Studio (AGPL-3.0, like Grove Control). OrcaSlicer (AGPL-3.0) is
documented there as a disabled second source: add it by uncommenting one line.

Each source provides two things:

- ``filaments_color_codes.json``: Bambu's colour table (``fila_id``, colour name, RGBA).
- the BBL filament profiles listed in the ``filament_list`` of ``BBL.json``: the Bambu Lab preset IDs and
  names (the ID is voted by majority over all of a preset's profiles, because upstream has stray ones; a tie
  exits non-zero). A profile carries ``setting_id`` ("GFSA18_05"); the ``tray_info_idx`` the printer reports
  is the same ID without the "S" and the version suffix ("GFA18").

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

OUTPUT = Path(__file__).resolve().parent.parent / "backend" / "app" / "data" / "bambu_filaments.json"
BAMBU_STUDIO_RAW = "https://raw.githubusercontent.com/bambulab/BambuStudio/master/resources/profiles/"
ORCA_RAW = "https://raw.githubusercontent.com/SoftFever/OrcaSlicer/main/resources/profiles/"


def source(name: str, repo: str, raw: str) -> dict[str, str]:
    return {
        "name": name,
        "repo": repo,
        "colours_url": raw + "BBL/filament/filaments_color_codes.json",
        "index_url": raw + "BBL.json",
        "profiles_url": raw + "BBL/",
        "licence": f"AGPL-3.0 ({name}, {repo}); Grove Control is AGPL-3.0 too",
    }


# Ordered: the first source wins, later ones only add what the earlier ones lack (conflicts warn).
SOURCES = [
    source("Bambu Studio", "https://github.com/bambulab/BambuStudio", BAMBU_STUDIO_RAW),
    # Optional second source, off by default; uncomment to merge OrcaSlicer's tables in behind Bambu Studio's.
    # source("OrcaSlicer", "https://github.com/SoftFever/OrcaSlicer", ORCA_RAW),
]

# fila_color_type in the upstream file is Chinese: single colour, gradient, multi-colour (split).
COLOUR_TYPES = {"单色": "single", "渐变色": "gradient", "多拼色": "multi"}
SETTING_ID = re.compile(r"^GFS([A-Z]\d{2})(?:_\d+)?$")
RGBA = re.compile(r"^#[0-9a-fA-F]{8}$")


def fetch_bytes(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:  # noqa: S310 - fixed https URLs above
        return response.read()


def fetch_json(url: str) -> dict:
    return json.loads(fetch_bytes(url))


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

    Upstream has stray profiles whose ``setting_id`` belongs to another preset, so the first one listed is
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


def presets(src: dict[str, str]) -> tuple[dict[str, str], str]:
    """Bambu Lab preset ID -> name for one source, voting over every profile of each ``Bambu ...`` preset.

    Also returns the profile pack version of its ``BBL.json``.
    """
    index = fetch_json(src["index_url"])
    paths: dict[str, list[str]] = {}
    for entry in index["filament_list"]:
        name = entry["name"]
        if " @" in name and name.startswith("Bambu "):
            paths.setdefault(name.split(" @")[0], []).append(entry["sub_path"])

    def read(sub_path: str) -> str | None:  # profiles that only inherit carry no setting_id of their own
        return fetch_json(src["profiles_url"] + urllib.parse.quote(sub_path)).get("setting_id")

    out: dict[str, str] = {}
    with ThreadPoolExecutor(16) as pool:
        for base, sub_paths in paths.items():
            series, warnings = vote(base, [i for i in pool.map(read, sub_paths) if i])
            for warning in warnings:
                print(f"warning: {src['name']}: setting_id disagreement", warning, file=sys.stderr)
            if series in out:
                raise ValueError(f"{series} is claimed by both {out[series]!r} and {base!r}")
            out[series] = base
    return dict(sorted(out.items())), str(index.get("version", ""))


def merge_sources(
    sources: list[tuple[str, dict[str, str], dict[str, list[dict]]]],
) -> tuple[dict[str, str], dict[str, list[dict]], list[str]]:
    """Merge ``(label, presets, colours)`` of several sources: the first wins, later ones only add.

    A later source adds a preset ID the earlier ones lack and a colour row (by series and its full RGBA
    list) they lack. Another name for a preset ID, or for a colour the earlier ones have, is kept
    as the earlier one says and reported in the returned warnings. Rows within one source are never
    merged with each other.
    """
    out_presets: dict[str, str] = {}
    out_colours: dict[str, list[dict]] = {}
    warnings: list[str] = []
    for label, src_presets, src_colours in sources:
        for series, name in src_presets.items():
            if series not in out_presets:
                out_presets[series] = name
            elif out_presets[series] != name:
                warnings.append(f"{label}: preset {series} is {name!r}, keeping {out_presets[series]!r}")
        for series, rows in src_colours.items():
            have = out_colours.setdefault(series, [])
            earlier = list(have)  # only rows of earlier sources can conflict: a source's own rows all stay
            for row in rows:
                same = next((r for r in earlier if r["rgba"] == row["rgba"] and r["type"] == row["type"]), None)
                if same is None:
                    have.append(row)
                elif same["name"] != row["name"]:
                    warnings.append(
                        f"{label}: colour {series} {'/'.join(row['rgba'])} is {row['name']!r}, keeping {same['name']!r}"
                    )
    for rows in out_colours.values():
        rows.sort(key=lambda r: (r["name"].lower(), r["rgba"]))
    return dict(sorted(out_presets.items())), dict(sorted(out_colours.items())), warnings


def main() -> int:
    gathered = []
    meta_sources = []
    for src in SOURCES:
        colours_bytes = fetch_bytes(src["colours_url"])
        try:
            preset_names, version = presets(src)
        except ValueError as error:
            print(f"error: {src['name']}: {error}", file=sys.stderr)
            return 1
        gathered.append((src["name"], preset_names, colours(json.loads(colours_bytes))))
        meta_sources.append(
            {
                "name": src["name"],
                "colours_url": src["colours_url"],
                "presets_url": src["index_url"] + " and the BBL/filament profiles it lists (setting_id, name)",
                "profile_pack_version": version,
                "colours_sha256": hashlib.sha256(colours_bytes).hexdigest(),
                "licence": src["licence"],
            }
        )
    merged_presets, merged_colours, warnings = merge_sources(gathered)
    for warning in warnings:
        print("warning:", warning, file=sys.stderr)
    first = meta_sources[0]
    data = {
        "_meta": {
            "description": "Bambu Lab filament colour names and preset names, trimmed from "
            + " then ".join(m["name"] for m in meta_sources)
            + ".",
            "upstream": [m["name"] for m in meta_sources],
            "sources": meta_sources,
            "source": first["colours_url"],
            "presets_source": first["presets_url"],
            "source_sha256": first["colours_sha256"],
            "profile_pack_version": first["profile_pack_version"],
            "upstream_commit": None,  # api.github.com is not reachable from the build; the hash and pack version stand in
            "retrieved": date.today().isoformat(),
            "licence": first["licence"],
            "trimmed": (
                "English colour names only (other languages and fila_color_code/color_code dropped); "
                "fila_color_type mapped to single/gradient/multi; colours upper-cased as RRGGBBAA without '#'; "
                "presets limited to Bambu Lab's own ('Bambu ...') with the ID derived from setting_id by "
                "majority vote over each preset's profiles"
            ),
            "refresh": "python scripts/update_bambu_filament_data.py",
        },
        "presets": merged_presets,
        "colours": merged_colours,
    }
    OUTPUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    corrections = json.loads(filament_data.CORRECTIONS_FILE.read_text(encoding="utf-8"))
    for warning in filament_data.correction_warnings(data, corrections):
        print("warning:", warning, file=sys.stderr)
    print(f"wrote {OUTPUT} ({sum(map(len, data['colours'].values()))} colours, {len(data['presets'])} presets)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
