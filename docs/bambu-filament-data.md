# Filament names and colours

Filament labels read "{series name} {colour name}", for example "Bambu Support For PLA/PETG Nature".
Both parts come from shipped data files, not from the database: the colour catalogue users edit does
not change labels (it still serves the inventory screens).

| File | Edited by | Holds |
|---|---|---|
| `backend/app/data/bambu_filaments.json` | `scripts/update_bambu_filament_data.py` only | A trimmed copy of Bambu Studio's Bambu data: Bambu Lab presets (ID and name) and colour rows |
| `backend/app/data/filament_corrections.json` | by hand | Grove's additions, replacements and removals, each with a reason, source and date |

`backend/app/utils/filament_data.py` merges them (corrections win) into one table. `BUILTIN_FILAMENT_NAMES`
in `preset_names.py` is that table's series names, and `services/filament_label.py` reads its colours. The
third-party and Generic series (eSUN, Overture, PolyLite, Generic PLA, ...) and their colours are corrections.

## Source and licence

The upstream is Bambu Studio (AGPL-3.0, like Grove Control, `https://github.com/bambulab/BambuStudio`, branch
`master`). `bambu_filaments.json` is a copy of data from it:

- colours: `resources/profiles/BBL/filament/filaments_color_codes.json`
- preset IDs and names: the `setting_id` and `name` of the `Bambu ...` profiles listed in
  `resources/profiles/BBL.json` (`GFSA18_05` is the preset `GFA18`). Upstream has stray profiles whose
  `setting_id` belongs to another preset, so the script takes the ID that most of a preset's profiles
  agree on, prints a warning for any disagreement and exits non-zero on a tie.

Both are read from `https://raw.githubusercontent.com/bambulab/BambuStudio/master/resources/profiles/`. The
file's `_meta` block records the source URLs, the retrieval date, the SHA-256 of the upstream colour file,
the profile pack version of `BBL.json`, the licence and what was trimmed: English colour names only, colours
as upper-case `RRGGBBAA`, the colour type reduced to single, gradient or multi, and only Bambu Lab's own
presets. `upstream_commit` stays empty because GitHub's API is not reachable from the build; the hash and the
pack version identify the upstream state. Never edit this file by hand; the next refresh would undo it.

### Sources, and adding OrcaSlicer

`SOURCES` in the script is an ordered list. The first source wins; a later one only adds series and colour
rows the earlier ones lack, and any conflict (another name for the same series ID or colour) prints a warning
and keeps the earlier value. It ships with Bambu Studio alone. OrcaSlicer (AGPL-3.0,
`https://github.com/SoftFever/OrcaSlicer`) is in the list as a commented-out line: uncomment it to merge its
tables in behind Bambu Studio's. When last compared (pack 02.09.00.89, Orca 02.08.00.16) every Orca colour row
was already in Bambu Studio's with the same name, and Bambu Studio had 24 more (PLA Palette, TPU 75A(2.85mm),
PETG Matte), so Orca adds nothing today.

## Refreshing

```bash
python scripts/update_bambu_filament_data.py
```

The script uses the standard library only and rewrites `bambu_filaments.json` from the sources in `SOURCES`. It never writes the
corrections file; it prints a warning for each correction that upstream now contains, contradicts or no
longer needs, so the correction can be retired. Then run
`pytest backend/tests/unit/test_filament_data.py backend/tests/unit/services/test_filament_label.py`. A series
ID that is new in the colour table fails `test_every_series_in_the_merged_colours_has_a_series_name` until a
preset correction names it.

## Adding a correction

Edit `filament_corrections.json`; one entry per line in `presets` or `colours`:

```json
{"series": "GFA05", "action": "add", "rgba": "E5B03DFF", "name": "Gold", "reason": "...", "source": "...", "date": "2026-12-14"}
```

- `series` is the `tray_info_idx`. `action` is `add` (new row, or rename the row with that `rgba`), `replace`
  (rename an upstream row) or `remove` (drop a row or preset; no `name`). A colour entry targets a
  single-colour row by `rgba` (`RRGGBBAA`); a preset entry targets the series ID.
- `reason`, `source` and `date` are required. Say where the name was confirmed (a Bambu page, a spool
  label), not that it seemed right. Never add a name you cannot confirm.
- Run the tests above. They check the shape of every entry and that labels stay unique.

## How a colour is named

Per series, rows are keyed by the first six hex digits of the colour. A tray's `8E8E8E80` and a 3MF slot's
`#8E8E8E` therefore get the same name. The alpha only separates rows of one series that share those
digits (`GFS05` `00000000` is "Nature", `000000FF` is "Black"; `GFC00` has the same pair), by exact match; a
6-digit colour in that case stays a hex. Alpha 00 only takes an alpha-00 row, so a transparent tray is never
named after a solid colour. Names stay per series: the same hex is "Jade White" in PLA Basic and "Ivory
White" in PLA Matte. A colour with no row shows "Clear" at alpha 00, else its hex. A series with no colour
rows (the Generic presets) shows "{series name} #HEX"; an unknown ID shows "{material} {id} #HEX"; an empty
ID shows the material and the hex. Matching is unchanged: it compares colours on their first six digits,
and alpha 00 stays its own value there.

Multi-colour and gradient rows are used only through their first colour, and only when no single-colour row
has that RGB and no other multi-colour row names it differently. Two Silk rows share `0047BB` ("Midnight
Blaze", "Neon City"), so that colour shows as a hex.

The default colour catalogue is only seeded into an empty table, so changes to `DEFAULT_COLOR_CATALOG` never
reach existing installs; that is one reason labels no longer read it.
