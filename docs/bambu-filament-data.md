# Bambu filament names and colours

Filament labels read "{series name} {colour name}", for example "Bambu Support For PLA/PETG Nature".
Two pieces of data feed them for Bambu Lab filament.

| Data | Where | Used for |
|---|---|---|
| Series names | `BUILTIN_FILAMENT_NAMES` in `backend/app/utils/preset_names.py` | `tray_info_idx` (for example `GFA18`) to "Bambu PLA Lite" |
| Colour names | `backend/app/data/bambu_filaments.json`, read by `backend/app/utils/bambu_filament_data.py` | series ID plus RGBA to "White", "Nature", "Gold" |

## Source and licence

`bambu_filaments.json` is a trimmed copy of data from OrcaSlicer (AGPL-3.0, like Grove Control):

- colours: `resources/profiles/BBL/filament/filaments_color_codes.json`
- preset IDs and names: the `setting_id` and `name` of the `Bambu ...` profiles listed in
  `resources/profiles/BBL.json` (`GFSA18_05` is the preset `GFA18`). Orca has stray profiles whose `setting_id` belongs to another
  preset, so the script takes the ID that most of a preset's profiles agree on, prints a warning for any
  disagreement and exits non-zero on a tie

Both are read from `https://raw.githubusercontent.com/SoftFever/OrcaSlicer/main/resources/profiles/`. The
file's `_meta` block records the source URLs, the retrieval date, the SHA-256 of the upstream colour file, the upstream commit (empty when GitHub's
API could not be reached, as for the first import), the licence and what was trimmed: English colour
names only, colours as upper-case `RRGGBBAA`, the colour type reduced to single, gradient or multi, and
only Bambu Lab's own presets.

## Refreshing

```bash
python scripts/update_bambu_filament_data.py
```

The script uses the standard library only and rewrites the file. Then run
`pytest backend/tests/unit/test_bambu_filament_data.py backend/tests/unit/services/test_filament_label.py`.
A series ID that is new in the colour table fails `test_every_series_in_the_colour_file_has_a_series_name`
until its name is added to `BUILTIN_FILAMENT_NAMES`; a preset whose name changed upstream fails the
preset test.

## How a colour is named

For a series ID that has rows in the file the colour is looked up by exact RGBA (a 6-digit hex means
alpha FF), then falls back to "Clear" at alpha 00, then to the hex. A series' own name for alpha 00
(`GFS05` `00000000` is "Nature") therefore wins over the generic "Clear". Matching is unchanged: alpha 00
is still its own value there.

Multi-colour and gradient rows are used only through their first colour, and only when no other row of
the series has that RGBA (a single-colour row wins over a multi-colour one). Series that are not in the
file (eSUN, Overture, Polymaker, the Generic presets) still use `FILAMENT_COLOUR_ROWS` and the colour
catalogue. For a Bambu ID that is in the file the colour catalogue is not consulted at all, so rows a
user added to the catalogue for a Bambu series no longer name colours for it (a colour the file does not
have shows as a hex). The default colour catalogue is only seeded into an empty table, so changes to
`DEFAULT_COLOR_CATALOG` do not reach existing installs; the file is shipped with the code, which is why
Bambu names come from it.
