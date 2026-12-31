"""Built-in filament preset names, keyed by ``tray_info_idx``.

Shared by the cloud routes and the filament label resolver so both read one table. The
name is the series name shown to the user ("Bambu PLA Matte", "eSUN PLA+", "Generic PLA"), so
it must be unique: a test checks that no two IDs share a name.

The table is data, not code: Bambu Lab's presets come from the Bambu Studio copy
(``data/bambu_filaments.json``) and the third-party and Generic series from Grove's corrections
(``data/filament_corrections.json``), merged by ``utils/filament_data``. See docs/bambu-filament-data.md.
"""

from backend.app.utils import filament_data

# Built-in filament ID → name mapping (fallback when cloud API and local profiles don't have the entry).
BUILTIN_FILAMENT_NAMES: dict[str, str] = filament_data.table().presets
