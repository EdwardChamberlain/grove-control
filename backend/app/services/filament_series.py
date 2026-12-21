"""The filament catalogue a user may choose from when overriding a queued job's filament.

Brand > family > series > colour, read from the shipped colour table (``utils/filament_data``). Display and
validation only: matching never reads this. A series is offered only for the material family a slot is
sliced for, since an override cannot change the family (``build_queue_filament_overrides``).

- brand: the first word of the series name; "Bambu" is shown as "Bambu Lab".
- family: the printer material the series name stands for (``printer_filament_type``), so a filled or foamed
  variant is a family of its own ("Bambu PLA Aero" is "PLA-AERO", not "PLA").
- short name: the series name without brand and material word (the first all-capitals word, else the first) ("Matte"), or what is left when the family word
  carries more than the family ("PLA+"), or the family itself when nothing is left.
- support materials ("Bambu Support For PLA") are not offered: they are not what a job prints with.
- colours: rows with a six-digit colour. A row whose first colour is clear (alpha ``00``) is left out,
  because a job's colour has no alpha and so can never name a clear filament.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

from backend.app.utils import filament_data
from backend.app.utils.filament_types import canonical_filament_type, printer_filament_type

_BRANDS = {"Bambu": "Bambu Lab"}
_CLEAR_ALPHA = "00"
_MATERIAL_WORD = re.compile(r"^[A-Z][A-Z0-9]*(-[A-Z0-9]+)*\+?$")


def _colours(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        first = row["rgba"][0]
        if first[6:8].upper() == _CLEAR_ALPHA:
            continue
        colour = {"name": row["name"], "hex": f"#{first[:6].upper()}", "hex2": None}
        if len(row["rgba"]) > 1:
            colour["hex2"] = f"#{row['rgba'][1][:6].upper()}"
        out.append(colour)
    return out


@lru_cache(maxsize=1)
def _all_series() -> tuple[dict[str, Any], ...]:
    table = filament_data.table()
    out = []
    for series_id, name in table.presets.items():
        colours = _colours(table.colours.get(series_id, []))
        words = name.split()
        if len(words) < 2 or not colours or any(w.lower() == "support" for w in words):
            continue  # a preset with no colour rows (the Generic ones) has nothing to choose
        brand_word, rest = words[0], words[1:]
        word = next((w for w in rest if _MATERIAL_WORD.match(w)), rest[0])
        material_word = word.rstrip("+")
        family = printer_filament_type(name)
        others = [w for w in rest if w is not word]
        short = " ".join(others) if others and word == material_word else " ".join(rest)
        short = short or material_word
        out.append(
            {
                "brand": _BRANDS.get(brand_word, brand_word),
                "family": family,
                "series_id": series_id,
                "series": name,
                "short_name": short,
                "colours": colours,
            }
        )
    return tuple(out)


def list_series(material: str | None = None) -> list[dict[str, Any]]:
    """The catalogue, in series-ID order; with ``material`` only the series of that material family."""
    if material is None:
        return [dict(s) for s in _all_series()]
    wanted = canonical_filament_type(material)
    return [dict(s) for s in _all_series() if canonical_filament_type(s["family"]) == wanted]


def find_series(series_id: str) -> dict[str, Any] | None:
    """One series by its ID, or None when it is not in the catalogue."""
    return next((dict(s) for s in _all_series() if s["series_id"] == series_id), None)
