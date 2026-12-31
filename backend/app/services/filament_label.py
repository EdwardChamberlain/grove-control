"""One display label for a filament, whether it comes from a printer tray or a 3MF slot.

The label is ``{series name} {colour name}``, for example "Bambu PLA Matte Ivory White".
It is display only: matching compares the underlying fields and never the label. It is a pure
function of its arguments and the shipped data files (``utils/filament_data``): no database, so the
colour catalogue users edit does not change labels.

- series name: ``tray_info_idx`` looked up in ``BUILTIN_FILAMENT_NAMES``, the one table
  of series names ("Bambu PLA Matte", "eSUN PLA+", "Generic PLA"). An ID not in the table,
  such as a custom or cloud preset, shows as "{material} {id}"; an empty ID shows the
  material alone. ``tray_sub_brands`` and ``filament_settings_id`` are deliberately not used: they can
  differ between the printer and the 3MF for the same ID.
- colour name: the series' own name for the colour, by its first six hex digits (see
  ``utils/filament_data``), else "Clear" for alpha 00, else the ``#RRGGBB`` hex. Never guessed: the same
  hex has different names in different series, so a name comes only from the series' own rows. A series
  with no colour rows (the Generic presets), a custom or empty ID, or a colour it does not list shows the hex.
"""

from __future__ import annotations

import re

from backend.app.utils import filament_data
from backend.app.utils.filament_types import canonical_filament_type
from backend.app.utils.preset_names import BUILTIN_FILAMENT_NAMES

CLEAR = "Clear"

_HEX = re.compile(r"^#?([0-9a-fA-F]{6})([0-9a-fA-F]{2})?$")


def normalize_hex(color: str | None) -> tuple[str, str | None]:
    """Split ``#RRGGBB``, ``RRGGBB`` or ``RRGGBBAA`` into (lower-case rgb, alpha or None).

    Returns ("", None) for anything else, which callers treat as "no colour".
    """
    match = _HEX.match((color or "").strip())
    if not match:
        return "", None
    alpha = match.group(2)
    return match.group(1).lower(), alpha.lower() if alpha else None


def resolve_family(family: str | None) -> str:
    # canonical_filament_type upper-cases but does not trim, so trim first.
    return canonical_filament_type((family or "").strip())


def series_name(family: str | None, tray_info_idx: str | None) -> str:
    """Series name for an ID: from the table, else "{material} {id}", else the material alone."""
    material = resolve_family(family)
    idx = (tray_info_idx or "").strip()
    if not idx:
        return material
    return BUILTIN_FILAMENT_NAMES.get(idx) or f"{material} {idx}".strip()


def resolve_colour_name(color: str | None, tray_info_idx: str | None) -> str | None:
    """The colour's name alone: the series' own name, else "Clear" for alpha 00, else None (no name).

    ``resolve_color`` is this with the ``#RRGGBB`` hex as the fallback.
    """
    rgb, alpha = normalize_hex(color)
    if not rgb:
        return None
    name = filament_data.colour_name(tray_info_idx, rgb, alpha)
    if name:
        return name
    return CLEAR if alpha == "00" else None


def colour_name_reason(color: str | None, tray_info_idx: str | None) -> str | None:
    """Why ``resolve_colour_name`` has no name, or None when it has one (or there is nothing to name).

    ``unknown_series``: a non-empty ID that is not in the series table, whether or not the tray has a
    colour (an empty ID with a colour counts too). ``generic``: a known series that has no colour rows
    (the Generic presets). ``not_listed``: a series with colour rows that does not list the colour.
    """
    if resolve_colour_name(color, tray_info_idx):
        return None
    idx = (tray_info_idx or "").strip()
    has_colour = bool(normalize_hex(color)[0])
    if idx not in BUILTIN_FILAMENT_NAMES:
        return "unknown_series" if idx or has_colour else None
    if not has_colour:
        return None
    return "not_listed" if filament_data.has_colours(idx) else "generic"


def resolve_color(color: str | None, tray_info_idx: str | None) -> str:
    """Colour text: the series' own name for the colour, else "Clear" for alpha 00, else ``#RRGGBB``.

    The name is looked up by the first six digits, so a tray's ``8E8E8E80`` and a 3MF slot's ``#8E8E8E``
    read the same; the alpha only separates colours of one series that share those digits. A series' own
    name for an alpha-00 colour ("Nature") therefore beats the generic "Clear".
    """
    rgb, _alpha = normalize_hex(color)
    if not rgb:
        return ""
    return resolve_colour_name(color, tray_info_idx) or f"#{rgb.upper()}"


def resolve_label(family: str | None, tray_info_idx: str | None, color: str | None) -> str:
    """Build ``{series name} {colour name}``, leaving out any part that is empty.

    ``family`` is ``tray_type`` or the 3MF ``type``; ``color`` is ``tray_color``
    (``RRGGBBAA``) or the 3MF ``color`` (``#RRGGBB``). The result depends only on the arguments.
    """
    name = series_name(family, tray_info_idx)
    if not name:
        return ""  # nothing is loaded (empty tray)
    return " ".join(part for part in (name, resolve_color(color, tray_info_idx)) if part)


def label_fields(family: str | None, tray_info_idx: str | None, color: str | None) -> dict:
    """The display fields for a filament: ``label``, ``series``, ``colour_name`` and ``colour_name_reason``.

    ``label`` is ``resolve_label``. ``series`` is the series name alone, and ``colour_name`` the series' own
    name for the colour (``resolve_colour_name``): None when it has none, with ``colour_name_reason`` saying
    why. An empty tray has no series, so no colour name either. Every emitter of tray data (the REST status,
    the WebSocket push, a job slot, a match and an available filament) gets these from here, so the frontend
    renders them and never names a colour.
    """
    series = series_name(family, tray_info_idx)
    named = bool(series)
    return {
        "label": resolve_label(family, tray_info_idx, color),
        "series": series,
        "colour_name": resolve_colour_name(color, tray_info_idx) if named else None,
        "colour_name_reason": colour_name_reason(color, tray_info_idx) if named else None,
    }


def add_labels_to_requirements(filaments: list[dict]) -> None:
    """Set the ``label_fields`` on each 3MF filament requirement dict, in place."""
    for f in filaments:
        f.update(label_fields(f.get("type"), f.get("tray_info_idx"), f.get("color")))
