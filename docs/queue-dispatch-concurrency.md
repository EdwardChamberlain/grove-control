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

- **Material:** the tray's material must be the slot's material. This check is
  always on. PA-CF, PA12-CF and PAHT-CF count as one material.
- **Nozzle (dual-nozzle printers):** the tray must feed the nozzle the slot was
  sliced for. It is skipped when a filament switcher is installed.
- **Finish (Match Finish):** the tray's filament preset ID must equal the one
  in the sliced file, and neither may be empty. Can be turned off per slot.
- **Colour (Match Colour):** the six colour digits must be equal. A clear
  spool is a colour of its own and does not match any job colour. Can be
  turned off per slot.

When several trays pass, "Prefer lowest remaining filament" decides if it is
on, then the lowest tray ID.

**A tray picked by hand** is stored on the slot as `pinned_tray_id` (a global
tray ID) in the queue item's `filament_overrides`. It is always honoured when
present, whatever the slot's Match Finish and Match Colour say. It only has to
exist, be the same material and not be used by another slot. If it is gone or
no longer fits, the slot has no tray: the job waits and is never silently
matched to another tray. The print dialog preview uses the same function and
the same rule.

**Nozzle diameter** is checked first, before any material, because it is a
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
tray? If the nozzle is fine but a slot has no tray, the job waits
with `Material not available: <material finish colour>` (plus `(Left Nozzle)`
or `(Right Nozzle)` on dual-nozzle printers). A check that is turned off for
that slot is left out of the name. The message does not say which check
failed. The queue never stores a tray assignment. When the job is dispatched,
the trays are chosen from what is loaded at that moment. If a slot no longer
has a tray (a spool was swapped meanwhile), or the nozzle was changed, the job
goes back to the queue, pending and held with the same message; it is not a
failed print. After a chamber heat soak this is a plain hold: the heaters are
switched off but the job needs no manual start and shows no error.

A missing per-slot flag means the check is on, and a new queue item's missing
`force_finish_match` is on whatever the colour flag says. A job without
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

**Known limitation:** vendor and brand are not compared. The printer does not
report a vendor and the sliced file only carries the preset's vendor, so Grove
matches how a slot is declared, not what is physically loaded. Two spools
declared the same way, for example Bambu and third-party "Matte Black" entered
as the same preset, are interchangeable.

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
