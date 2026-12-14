# Queue dispatch concurrency

Grove can upload queued jobs to independent printers in parallel. Configure
`queue_max_concurrent_uploads` in Settings → Concurrent printer uploads (or via
the settings API) to choose the maximum number of active upload/session
workers. The valid range is 1–16 and the default is 1, which preserves the
legacy serialized behavior.

The limit is a refillable pool: when one worker finishes or fails, the next
eligible queued item can use that slot. A printer reservation is separate from
the pool slot, so two jobs targeting the same printer remain serialized even
when the pool limit is higher. Pending jobs explain whether they are waiting
for an upload slot or a printer reservation. Queue state and dispatch
recovery remain durable; cancellation, disconnect, restart, and worker
failure release the in-memory reservation and leave the item for the normal
retry/recovery path.
Pool capacity is applied before model-targeted assignments are persisted, so
an Any Machine job waiting for a pool slot remains eligible for a fresh printer
match on the next scheduler pass.

Before source preparation or FTP I/O, each worker claims its queue row in the
database together with the printer selected for that pass. A reassignment that
wins before the claim is rejected and retried on a later pass; claimed rows
cannot be reassigned or selected by another worker. Cancellation and deletion
cancel the matching worker, and a final compare-and-set prevents a cancelled
or removed row from publishing an MQTT print command.

## Filament matching

A queued job starts on a printer only when every filament slot of the sliced
file can be given a loaded tray. Each check is a plain yes or no; nothing is
ranked by how close it is, and a tray is never used for two slots.

- **Series (Match Series on, the default):** the series ID, the filament
  preset ID the printer reports for the tray (`tray_info_idx`), must equal the
  one in the sliced file, and neither may be empty. The ID names a whole
  product line including its brand ("Bambu PLA Matte", "eSUN PLA+", "Generic
  PLA"), so it also implies the material, which is not compared separately.
- **Material (Match Series off):** the tray's material must be the slot's
  material, whatever the series or brand. PA-CF, PA12-CF and PAHT-CF count as
  one material. This is the level a slot falls back to, not a check that is
  stacked on top of the series.
- **Nozzle (dual-nozzle printers):** the tray must feed the nozzle the slot was
  sliced for. It is skipped when a filament switcher is installed.
- **Colour (Match Colour):** the six colour digits must be equal. A clear
  spool is a colour of its own and does not match any job colour. Can be
  turned off per slot.

Series and colour are independent switches per slot, which gives the three
useful intents:

| Intent | Match Series | Match Colour |
|---|---|---|
| Exact product and colour ("this Bambu PLA Matte White") | on | on |
| Any series of this colour ("any PLA that is white") | off | on |
| Any series, any colour ("any PLA") | off | off |

The fourth combination, this series in any colour, is also allowed.

When several trays pass, "Prefer lowest remaining filament" decides if it is
on, then the lowest tray ID.

**A tray picked by hand** is stored on the slot as `pinned_tray_id` (a global
tray ID) in the queue item's `filament_overrides`. It is always honoured when
present, whatever the slot's Match Series and Match Colour say. It only has to
exist, be the same material (even when the slot matches on series) and not be
used by another slot. If it is gone or
no longer fits, the slot has no tray: the job waits and is never silently
matched to another tray. The print dialog preview uses the same function and
the same rule.

**Nozzle diameter** is checked first, before any series or material, because it is a
property of the printer and not of a tray. The size the file was sliced for
must be mounted or sit in an H2C rack position, compared by equality after
rounding both sizes to 0.01 mm (0.45 mm is not 0.4 mm). On a dual-nozzle
printer either mounted nozzle passes. A file with no sliced size, or a printer
that has not reported its nozzles, never holds a job. If the nozzle is not fitted,
the job waits, still pending, with `Nozzle not available: 0.4 mm`, and the
hold clears when a matching nozzle is fitted. It is shown even while the printer
is busy, and a printer that cannot take the job is not powered on for it. A job for a model rather than
one printer is only offered printers that have the nozzle, and the message is
shown only when none of them do. A job pinned to one printer waits until the
nozzle is fitted.

**The queue checks compatibility; dispatch assigns.** Each scheduler pass asks
one question: can this printer take the job, and can it give every slot a
tray? If the nozzle is fine but a slot has no tray, the job waits with the
name of the level that failed. A slot that matches on series is listed under
`Series not available:` and a slot that matches on material only (Match Series
off) under `Material not available:`; slots of one level are joined by `, ` and
a job with both levels shows the two groups joined by `; `, for example
`Series not available: Bambu PLA Matte Ivory White; Material not available:
PETG`. On dual-nozzle printers each slot gets `(Left Nozzle)` or `(Right
Nozzle)`. A slot is named by its series name, from one table keyed by series ID
(`Bambu PLA Matte`, `eSUN PLA+`; a series the table does not know shows the
material and the raw ID, `PLA P4d64437`), followed by its colour name when
Match Colour is on. The same hex has different names in different series (white
is "Jade White" in Bambu PLA Basic and "Ivory White" in Bambu PLA Matte), so each
series lists the colour-catalogue rows that name it (manufacturer and material);
a series with no rows, a custom ID and a slot that matches on material only show
`#RRGGBB`. The Generic PLA and Generic PETG series use the catalogue's PLA and
PETG rows of any manufacturer. A slot
matching on material only is named by its material alone. The message does not
say whether the series or the colour was the miss. The queue never stores a tray assignment. When the job is dispatched,
the trays are chosen from what is loaded at that moment. If a slot no longer
has a tray (a spool was swapped meanwhile), or the nozzle was changed, the job
goes back to the queue, pending and held with the same message; it is not a
failed print. After a chamber heat soak this is a plain hold: the heaters are
switched off but the job needs no manual start and shows no error.

A missing per-slot flag means the check is on, and a new queue item's missing
`force_series_match` is on whatever the colour flag says. A job without
material information is never valid and is never dispatched unverified: when
its file cannot be read and no per-slot settings are stored it waits with
`Filament requirements unavailable`, and when the file is readable but declares
no filament (a template with no slice info) it waits with `Filament requirements
unavailable: no filament information in file`. Dispatch returns it to the queue
the same way as a material miss, and so it does when the printer's status is
missing at that moment (`Printer status unavailable`). Each hold clears by
itself once the slots or the status can be read. A job whose files
were deliberately deleted keeps its own, separate hold ("Every file for this job
has been deleted").

**Per-slot settings are the only matching settings.** A queue item stores
`force_color_match`, `force_series_match` and `pinned_tray_id` per slot, and
nothing at job level: there is no job-wide colour switch, no stored AMS mapping
and no stored list of required material types. A request that still sends
`force_color_match` (job level), `ams_mapping` or `required_filament_types` to
the queue create or update endpoints, the webhook `queue/add` or the library
`add-to-queue` is rejected with a 422 that names the replacement. New slots
have both checks on.
The queue label ("Any H2D (PLA, PETG)") and the printer selector's eligibility
check derive the material types from the slots. A virtual printer's "queue
force colour match" setting is the default of both checks (Match Colour and
Match Series) of the slots of the jobs it creates. Changing a job's plate
keeps each slot's two switches (by slot number) but not its pinned tray.

**Upgrading from the job-level fields (#446).** On the first start after the
upgrade, `run_migrations()` folds the old fields into per-slot settings for jobs
that can still be dispatched (pending, preheating, skipped or dispatching, and their cross-model candidates),
then drops the columns `print_queue.force_color_match`, `ams_mapping` and
`required_filament_types` (and the candidates' `ams_mapping` and
`required_filament_types`). For each such job:

- with per-slot settings, every slot gets explicit `force_color_match` (its own
  value, else the job-level one) and `force_series_match` (its own value, else
  the slot's colour value); with the job-level switch off, the slots of the
  file that the settings leave out are added with both checks off;
- without per-slot settings and with the job-level switch on, nothing is
  written, because a missing flag already means on;
- without per-slot settings and with the job-level switch off, the slots are
  read from the job's file with both checks off; a file that cannot be read
  leaves the job as it is, and it then waits with `Filament requirements
  unavailable`;
- a slot with both checks off keeps the tray it was mapped to as
  `pinned_tray_id`; every other stored tray is dropped, since dispatch assigns
  it again.

Data is migrated first, in one savepoint: if that fails, startup stops with
every column and row untouched. The columns are dropped afterwards, only when
present, so the migration can run again safely. Dropping a column needs SQLite
3.35 or newer (the Docker image runs Python 3.13, whose SQLite is newer;
PostgreSQL has no such limit). On an older SQLite the columns stay in place with
a warning in the log. Nothing reads them, and they do no harm.

A backup made by an older release and restored into PostgreSQL goes through the
same conversion before its rows are imported. Each job's file is looked up in
the restored backup first and then in the data directory (the backup has no
library directory, so library files and candidates come from the data
directory; absolute external-library paths are used as stored). A job whose file
cannot be found anywhere, or has no filament information, is not converted: it
keeps the stricter defaults (all checks on, no pinned tray) and a warning naming
it is logged. If the backup is too old for the conversion to run at all, a
warning is logged and the restore continues without it.

**Series and brand.** The brand is compared through the series ID: built-in
presets carry it ("Bambu PLA Matte" and "eSUN PLA+" are different IDs), so with
Match Series on a Bambu spool does not stand in for another brand's. Turn Match
Series off to accept any brand of the material. **Known limitation:** Grove
matches how a slot is declared, not what is physically loaded. The printer
reports the preset the spool was set up with, so two spools declared the same
way, for example a third-party "Matte Black" entered as the same preset as a
Bambu one, are interchangeable, and custom presets (IDs such as `P4d64437`)
only equal themselves.

## Rollout

1. Leave the setting at `1` after deployment and confirm normal queue dispatch
   and recovery behavior.
2. Increase it gradually (for example, `2`, then `4`) while watching printer
   connectivity, host bandwidth, and queue error logs.
3. Raise it only when the Grove host and printer network can sustain the added
   concurrent FTP sessions. The FTP layer uses a dedicated executor so queue
   uploads do not consume the application's shared default executor.

## Rollback

Set `queue_max_concurrent_uploads` back to `1`. Existing workers are allowed
to finish, while subsequent scheduler passes dispatch one upload/session at a
time. If an in-flight worker is cancelled by shutdown or loses its connection,
the existing durable stale-dispatch recovery handles the queue item; no
database migration is required for this setting.

## Printer card queue cost

The printer card's queue and count call `GET /api/v1/queue/?printer_id=N&compatible=true`,
which runs the same fit check as dispatch for every pending item that could go to that
printer. Each check parses the item's 3MF (in a worker thread, from the rows the list already
loaded; nothing is cached). The remaining cost per poll (every 30 s, and on a tray or nozzle
change) is therefore pending items x printer cards on screen, deduplicated to one request per
printer because the card and its count share a query. Watch this on a large queue shown on
many cards at once.

Known difference from dispatch: the card does not apply the sliced-for-model gate
(`is_gcode_compatible`, which refuses a 3MF sliced for an incompatible printer model). That gate
lives in the scheduler, outside the matching service, so a job can appear on a card that dispatch
would later hold for that reason.
