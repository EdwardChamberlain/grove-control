# Changelog

## Unreleased

- **Breaking (source installations):** the built web interface is no longer committed to the repository. After
  updating, run `npm ci && npm run build` in `frontend/` (Node.js 22.22 or later) before restarting, including after
  an update from the web interface. If `git pull` refuses because of files in `static/`, run `git restore static`
  first. The in-app updater now fails instead of reporting success when it cannot build. Docker images are not
  affected (#532).
- **Breaking:** the print queue no longer accepts or returns `nozzle_mapping` or `nozzles_info`. Only the removed
  virtual printer filled them from the slicer, so H2C nozzle-rack jobs now always use the printer's automatic nozzle
  choice. API clients that set `nozzle_mapping` should stop sending it (#526).
- Archives: a file that fails to archive part way (for example on a full disk) no longer leaves a folder and a copy of
  it behind (#527).
- **Breaking:** the virtual printer has been removed, including its Archive, Review, Queue and Proxy modes (#512).
  Grove can no longer be added as a printer in Bambu Studio or OrcaSlicer. To send a sliced job to Grove, upload the
  `.3mf` file in Files; to print straight from your slicer, connect it to the printer itself.
- **Breaking:** on upgrade, uploads still awaiting review are added to History, then the virtual printer's settings
  and `virtual_printer/` data folder (certificates and upload cache) are deleted. Take a backup first. An upload that
  cannot be archived, or when the whole uploads folder is missing, is kept and retried at the next start. One whose
  file had already been deleted is dropped and named in the log (#512).
- **Breaking:** the `/api/v1/virtual-printers`, `/api/v1/pending-uploads`, `/api/v1/settings/virtual-printer` and
  `/api/v1/settings/network-interfaces` endpoints are gone, as are the `virtual_printer_*` settings fields (#512).
- **Breaking:** the Docker image no longer includes the Tailscale CLI or the permission to listen on ports below 1024,
  and the installer's `--redirect-990` option is gone. If `PORT` is below 1024, choose a higher one. See
  [UPDATING.md](UPDATING.md) for the lines to remove from your `docker-compose.yml` (#512).
- Queue: in German, Spanish, French, Italian, Brazilian Portuguese and Turkish, the plate-clear button now reads as
  an action instead of looking as if the plate had already been cleared, most visibly in its short form on phones. The
  same new wording is used on printer cards and camera tiles (#505).
- Slicing: the filament preset filled in by default now gets credit for colour only when it matches the model's
  colour exactly. A close shade no longer counts, so you may sometimes need to pick the preset yourself (#514).
- Print dialog: the postpone time field no longer cuts off the AM/PM suffix in browsers that show a 12-hour time
  (#499), and on narrow phones the time moves below the date so both can be read in full. The field still follows the
  browser's language rather than the app's time format setting.
- Library: files added to the queue from the library are now numbered after the other unassigned pending jobs, as in
  the print dialog, instead of after the highest position of any job (any printer, finished ones included) (#485).
- Queue: the webhook queue-add now refuses, with a 400, a file sliced for a printer it cannot run on. Assigning a
  printer to model-targeted jobs with bulk edit now replaces the model and location target instead of keeping both
  (#493).
- Appearance: Safari's Adaptive Dark Mode should no longer recolour Grove, which turned some white text black in the
  dark theme. No browser setting needs changing (#508).
- Queue: holding the queue no longer adds a box that pushes the queue down (#504). The switch is now labelled
  "On hold" in orange, and the "Up next" heading says no queued jobs will start (not on phones). The page no longer
  says that jobs already started will finish, or to turn off Hold Queue to resume; both still apply.
- Queue: while the queue is held, the hold switch is now named "On hold" to match its visible label, so voice control
  finds it by what it says (#507).
- Queue: in the dark theme (on the Print Queue page and the kiosk), the labels and icons on the purple and green job card gutters and the footer button text
  are now white. "Mark plate as cleared" now fills the end of its card's footer strip like the other footer buttons, still
  in yellow, and reads "Clear" on phones (#502).
- Queue: the Start Now and Skip heat soak buttons now fill the end of their job card's footer strip, with a larger
  touch target that is easier to hit on a touch screen. Skip heat soak is now labelled "Skip soaking"
  instead of showing only an icon. On phones the buttons read "Start" and "Skip", and the heater wait reads "Waiting
  for heater"; the "Staged" tag in the strip shows as its hand icon. Both buttons now follow your accent colour, and the
  messages after skipping use the same "soaking" wording (#365).
- Queue: the postpone date and time fields now appear directly below the Postpone print toggle, not below the
  location filter (#490).
- Cancelling a job, holding the queue and other queue changes no longer fail with "database is locked" while a file from the library is uploading to a printer.
- Queue: a new Hold Queue switch on the Print Queue page stops every queued job from being dispatched until you turn it
  off (#338). Jobs already printing finish; a job that has begun heat soaking carries on and prints. Job order
  and job settings are unchanged, and the hold survives a restart. Changing it needs the "Update All Queue" permission
  (the default Operators group does not have it, and API keys cannot set it). API: `GET` and `PUT /api/v1/queue/hold`
  with `{"held": true}`.
- Queue: the summary bar no longer shows the History count, which the History tab already shows. On phones it shows the
  remaining counts as icons and numbers, and Add Job has its own row (#338).
- Print dialog: no target model or printer is preselected, and Print stays disabled, until the file's sliced model has
  loaded, so a job can no longer be submitted against the wrong model while the dialog is still loading (#491).
- Queue API: adding, editing and bulk-editing queue items now reject a printer or target model the file was not sliced
  for with a 400. A bulk edit containing any such item, or assigning a printer to a job with printer alternatives,
  changes nothing. Editing a job already queued for an incompatible model now preselects a compatible one; saving
  then clears its filament overrides, as changing the model always has (#491).
- Queue: the scheduler now runs as soon as a job is added to the queue or a
  printer's plate is cleared (#418), instead of waiting for its next 30 second
  check, so a new job starts straight away on an available printer. The
  periodic check is unchanged as a fallback.
- Queue: the "Filament to use" picker now offers the whole filament catalogue, not only what is loaded (#469).
  Open it to choose from Loaded now, then browse Brand > Family > Series > Colour, or type to search every
  colour (for example "matte red"). Match Series and Match Colour check against the filament you select, so a job for a loaded filament marked
  "No series" waits while Match Series is ticked; untick it to run the job. The choice keeps the series, so two loaded trays that differ only by series (Matte white and
  Basic white) are now separate options, and a job queued for a colour that is not loaded yet waits for it as
  before. Only series of the slot's material are listed, since an override cannot change the material. API:
  `filament_overrides` entries take an optional `tray_info_idx` (series ID); without one the slot keeps the
  sliced file's series, as before, so stored overrides need no migration. New endpoint
  `GET /api/v1/printers/filament-series?type=PLA` serves the catalogue.
- Navigation: the Maintenance item shows a numbered badge counting the overdue and due-soon tasks across printers, as
  the Maintenance page's status view counts them (#462). It hides when nothing needs attention and updates as task
  status changes.
- Breaking: 3MF files whose `Metadata/slice_info.config` has no `<plate>` wrappers (written by old slicers) are no
  longer read (#473). Grove treats them as having no filament data, so a queued print from one is held with "Filament
  requirements unavailable: no filament information in file", and archive and library filament lists show none.
  Re-slice the file with a current Bambu Studio or OrcaSlicer, which wrap every plate.
- Security: upgraded the frontend's `i18next` to 27.2.16 and `react-i18next` to 18.0.4, which clears the moderate
  advisory GHSA-6jcc-5g8w-32mx and leaves `npm audit --omit=dev` clean (#476). Building the frontend now needs
  Node.js 22 or later, as the new versions require; the Docker image and CI already use it.
- Filament usage: a queue print now stores the tray mapping dispatch assigned on its queue item (new nullable
  `dispatched_ams_mapping` column), so usage is still charged to the dispatched spool, not an AMS filament backup
  substitute, after Grove restarts mid-print. It ranks above the live printer mapping, as before the matching rework
  (#468).
- Security: upgraded the frontend's `vite` to 8.4.4, which fixes the critical
  dev-server remote code execution advisory GHSA-p4f5-76q4-ffq7 and the failing
  Frontend Security Audit check (#466).
- Queue: adding a multi-plate sliced file no longer fails with "Cannot override
  unknown sliced filament slot(s)" (#464). Colour and material overrides for
  filament slots that only other plates use are now dropped for each plate's
  queue item, when adding it, editing it or queueing cross-model alternatives,
  while slots the file does not contain are still rejected. A plate that uses no
  filament now keeps none of another plate's overrides, where cross-model
  alternatives used to keep them all.
- Printers: the AMS tray hover card is redesigned (#457). The header strip shows the colour name from the
  tray's own series (a matte white tray reads "Ivory White", not the Basic "Jade White") with the hex under it, or
  the hex and a reason when the series has no name for it. Rows show the material family, K factor, series
  (with its series ID), Remaining (renamed from Fill; it reads "59%", or "590g • 59%" with the assigned
  spool's weight first when a spool is assigned and the fill level is known) and the assigned spool (its name links to the inventory;
  an Assign spool button shows when none is assigned), and Configure, Re-read RFID, Load and Unload sit in a 2x2 grid of labelled buttons. The BBL badge is gone.
  The printer status API adds `series`, `colour_name` and `colour_name_reason` to each tray.
  The card's Profile row is labelled "Slicer profile".
- Printers: a tray's colour name, series and label no longer vanish after the first live printer update (#457).
  The live update now carries the same naming fields as the status API.
- Print dialog: filament names and tray choices now come only from the backend (#458). This is not a pure
  refactor; what changes for you:
  (1) Names come from the series-aware lookup: sliced filaments, loaded trays, the matched tray and every
  "Filament to use" list read like "Bambu PLA Matte Ivory White" or "Bambu PLA Basic Jade White" (the same
  white differs by series) instead of a name guessed from the hex, and a model-based list shows two trays that
  differ only by series as two choices.
  (2) A manual tray pick lists exactly the trays the matcher honours a pin to: the slot's material, on any
  nozzle. The multi-printer editor used to narrow a dual-nozzle slot to its own nozzle and now lists trays on
  either nozzle, like the single-printer one.
  (3) Model-based assignment ("Any X1C"): for a slot sliced for one nozzle, a filament whose printer reports no
  nozzle for it (a printer with no AMS nozzle map, such as a single-nozzle model in a cross-model job) is no
  longer offered, as dispatch would not use it either; before, it was offered.
  (4) A tray picker with no eligible tray is disabled instead of showing an empty list.
  `GET .../filament-requirements`, `POST /queue/filament-match` and `GET /printers/available-filaments` send
  the new `label`, `series`, `colour_name` and `colour_name_reason` fields; the preview returns
  `eligible_trays` per slot and `available-filaments` takes repeatable `slot=<id>:<material>[:<nozzle>]` and
  returns `eligible_slot_ids`. A slot's `color_name` is no longer accepted in
  `filament_overrides` (see the BREAKING Queue entry). `GET /printers/available-filaments` now returns 400 for a slot ID of 0
  or one with non-ASCII digits (it used to accept slot 0); slots are 1-based.
- BREAKING, Filament labels: series and colour names now come from shipped data files instead of the
  colour catalogue (#455). Bambu Lab names come from a trimmed copy of Bambu Studio's Bambu tables (with a script to refresh it,
  and OrcaSlicer as an optional second source), and the
  third-party and Generic series from a hand-edited corrections file. Colours you add or edit in the colour
  catalogue no longer change a label (the inventory screens still use it). Colours are named by their first
  six hex digits per series, so a tray's `8E8E8E80` and a 3MF slot's `#8E8E8E` read the same; the alpha only
  separates colours of one series that share those digits. New series: Bambu PLA Lite, Tough+, Translucent,
  Pure, Palette, PETG Matte, TPU 90A/85A and TPU 75A(2.85mm). Silk gold, Silk+, the Support filaments,
  PVA and TPU 95A HF now name
  their colours, and a Bambu Support For PLA/PETG tray at `00000000` reads "Nature" instead of "Clear".
  The Generic presets no longer name colours ("Generic PLA #000000"). Names the catalogue gave a Bambu
  series that Bambu's table does not list (for example Silk and PLA Tough sibling colours) show as a hex.
  Matching is unchanged.
- Queue: cross-model alternatives now check their per-slot filament overrides like a single file does (#470).
  An invalid pinned tray, a non-boolean match flag, a material-family change or an unknown slot returns a 400
  instead of being stored as sent.
- BREAKING, Print dialog: `POST /api/v1/queue/filament-match` now returns 422 for a slot ID that is not in the
  file (#470); the message names the plate ("Slot IDs not on plate 2: 3") when the slot exists only on another plate.
- Queue: the printer card's "Next in queue" and its count now show exactly the
  jobs dispatch would consider for that printer (#451). The backend decides,
  with the same fit check as dispatch on the printer's live trays (nozzle,
  series or material, colour and pinned trays), instead of the browser comparing
  material types alone. `GET /api/v1/queue/` takes a new `compatible=true`
  option, used with a `printer_id`, that keeps only the jobs that printer can
  take. A job whose file cannot be read is no longer shown on any printer card.
- Queue: a job sliced for a nozzle size that is not fitted is now held in the
  queue with "Nozzle not available: 0.4 mm" instead of failing when it reaches
  the printer (#436). It is the first step of the same fit check as the
  material, so it is also checked at dispatch, where the job returns to the
  queue held. The hold clears once a matching mounted or H2C rack nozzle is
  fitted. A job for a model, rather than one printer, only goes to printers
  that have the nozzle. Sizes are compared exactly after rounding to 0.01 mm,
  so a 0.45 mm nozzle no longer counts as 0.4 mm. A job pinned to one printer
  waits until the nozzle is fitted.
- BREAKING, Queue: the job-level `force_color_match`, `ams_mapping` and
  `required_filament_types` are removed from the queue API (#446): from the
  create and update requests and the queue item response, from the webhook
  `queue/add` request and from the library `add-to-queue` request. A request
  that still sends one is rejected with a 422 that names the replacement. A
  tray picked by hand is now the per-slot `pinned_tray_id` in
  `filament_overrides`. A slot's `color_name` there is removed too (nothing read
  it) and is rejected with a 422, on the queue, webhook and cross-model requests.
  The webhook `queue/add` request now validates `filament_overrides` with the same schema as the queue, so a
  malformed override returns 422 where it used to be checked later and return 400.
  Matching is set per slot only, with
  `force_color_match` and `force_series_match` both on for a new slot.
  Changing the plate of a job keeps its per-slot switches (not the picked
  trays).
  The database columns are dropped on the first start after the upgrade. Jobs
  still waiting (including skipped ones) keep their behaviour: their old
  job-level setting and any tray picked by hand with both checks off are
  written to their slots first. A SQLite backup restored into PostgreSQL gets
  the same conversion, reading each job's file from the backup or, for library
  files, from the data directory; a job whose file cannot be found keeps the
  stricter defaults (all checks on, no pinned tray) and a warning is logged.
  The queue label "Any H2D (PLA, PETG)" and the printer selector use the slot
  materials instead. A virtual printer's queue colour match setting still sets
  the default of both checks (Match Colour and Match Series) of the slots of
  its jobs. SQLite older than 3.35 keeps the unused columns and logs a warning.
- Queue: the Filament Mapping panel in the print and edit queue item dialog is
  now a table (#438) with Sliced Filament, Filament to use, Match Series and
  Match Colour columns. Each slot has its own Match Series and Match Colour
  checkbox, both on for new jobs, in every panel (one printer, several
  printers, any printer of a model). Picking a tray by hand pins it to the slot,
  turns the select blue and greys out the slot's checkboxes; "Use Sliced
  Filament" (was "Use Sliced Profile") restores them. Names such as "Bambu PLA
  Matte Ivory White" come from the shared label, and dual-nozzle printers show an [L]
  or [R] badge after the name. The small line under the name reads the series
  ID, the colour and the weight, such as "GFA01 · #BB3D43 · 36.5g". The two
  checkboxes use the app's green accent rather than the browser's default look,
  as does the "Custom printer mapping" checkbox in the printer selector. The dialog no longer matches filaments itself:
  it asks the queue's matcher, so what it shows is what the queue does.
- Queue: the per-slot "Match Finish" of this release is now "Match Series"
  (#453), and each slot is compared on one of two levels. With Match Series on
  (the default) the series ID the printer reports for the tray, the filament
  preset ID such as "Bambu PLA Matte" or "eSUN PLA+", must equal the one in the
  file, and neither may be empty; the ID names the product and its brand, so
  the material is not compared separately. With it off, the material must be
  equal, so another brand of the same material is accepted. Match Colour is
  unchanged. The column has a tooltip with an example in all languages. A held
  job names the level that failed: "Series not available: Bambu PLA Matte Ivory
  White" for slots that match on series and "Material not available: PETG" for
  slots that match on material only (both appear, separated by "; ", when a job
  has both). The per-slot field is renamed `force_series_match` everywhere
  (queue API, `filament_overrides`, the filament match preview and the upgrade
  conversion of #446); the old name was never released, so it is not read and a
  development database that stored `force_finish_match` treats it as on. Names
  read "<series name> <colour name>" from one table keyed by the series ID
  ("Bambu PLA Matte Ivory White"); an ID Grove does not know shows the material
  and the raw ID ("PLA P4d64437"), and an empty one the material alone. Colour
  names are series-keyed: the same hex is "Jade White" in Bambu PLA Basic and
  "Ivory White" in Bambu PLA Matte, so a Bambu series does not borrow another
  series' colour names.
- Queue: one filament matcher now decides whether a job can start, why it
  waits and which tray each slot uses (#435). The series ID or
  the material (PA-CF, PA12-CF and PAHT-CF are one family; Match Series), the
  nozzle side on dual-nozzle printers and the exact colour (Match Colour) are
  yes or no checks; near colours, type-only fallbacks and ranking by closeness are
  gone, and a clear spool is no longer taken for a black one. Each slot's
  `filament_overrides` entry gains `force_series_match` and `pinned_tray_id`
  (a tray picked by hand, always honoured). A missing flag means the check is
  on (the series check no longer follows the colour check when a job is
  queued), and a job without material information waits with "Filament
  requirements unavailable" (file unreadable) or "Filament requirements
  unavailable: no filament information in file" instead of being dispatched
  unverified, as does a dispatch while the printer's status is missing
  ("Printer status unavailable"). Starting a held job by hand now checks the
  filament deficit against the trays it would use. The queue only
  checks that every slot has a tray; the trays are chosen when the job is
  dispatched, from what is loaded then, and a job whose spool was swapped in
  the meantime returns to the queue held instead of failing. The queue no
  longer stores an AMS mapping for the job. A job with no usable tray waits
  with "Series not available: Bambu PLA Matte Ivory White (Left Nozzle)". New
  `POST /api/v1/queue/filament-match` previews the result for a file and
  printer.
- BREAKING, Queue API: the queue endpoints now return 422 for the removed job-level fields `ams_mapping`,
  `force_color_match` and `required_filament_types` (#446). They are replaced by the per-slot
  `filament_overrides` entries: `force_color_match`, `force_series_match` and `pinned_tray_id` (a manual tray
  pick, instead of `ams_mapping`). The types now come from the file's sliced filaments. This applies to creating
  and updating queue items, adding library files to the queue, cross-model candidates and the webhook queue
  endpoint, so older scripts, webhooks and browser tabs left open from before the upgrade must be updated or
  reloaded.
- Queue: a 3MF that can be read but holds no filament data is now held ("Filament requirements unavailable: no
  filament information in file") instead of being dispatched on a guess. A queued job with colour matching off
  whose file could not be read when the database was upgraded keeps no per-slot settings for the slots it
  could not list, so those are matched with Match Series and Match Colour both on. Editing a queued item whose stored slots have
  no Match Series setting (created before Match Series existed) opens with Match Series on.
- API: AMS trays in the printer status response and the filament requirements
  of archives and library files now carry a `label` such as "Bambu PLA Matte Ivory
  White" (#437). It is the same for a loaded tray and a 3MF slot, and a preset
  ID Grove does not know (a custom preset) is shown as the raw ID.
- Queue: the "Location Filter (optional)" dropdown no longer sits above the
  filament and print options in the add and edit queue item modal (#432). It is
  now a "Location filter" toggle under Queue options that expands to the
  location picker when switched on, like Postpone print and Chamber heat-soak.
- Queue: the summary bar no longer wraps untidily (#427). It stays on one row
  when everything fits and only wraps when it has to, dropping the next
  finishing printer and Add Job to a second row together. The rows are the same
  height, and no divider is ever left at the start of a wrapped line.
- Security: the frontend now uses DOMPurify 3.5.1, which fixes two high
  severity `SAFE_FOR_TEMPLATES` sanitiser bypasses (#428). The i18next advisory
  from the same issue is not yet fixed.
- Queue: the summary bar now shows "Next finishing" (#425), the running printer
  that finishes soonest with its progress and time left, as the Printers page
  already did. It is hidden when no printer is printing. Both pages share one
  component, and the label on both pages changes from "Next available" to
  "Next finishing" because it only considers running prints, not idle printers.
- Queue: the Timeline tab now shows the queue of a printer that is waiting for
  a plate clear (#420). Its jobs used to disappear because nothing was anchoring
  them. They are now forecast from now, as if the printer were released at this
  moment, and move back with the clock until it is. The printer's row is
  highlighted in yellow with the hand icon and "Waiting for plate clear", the
  forecast bars are dashed yellow and the legend explains them. With plate-clear
  tracking turned off nothing changes.
- Queue: a job postponed to a later time no longer shows a stale "Busy" waiting
  reason (#422). It now reads as Scheduled with its start time. A leftover
  reason that clears by itself, such as a busy printer, is dropped when the job
  is postponed and the card ignores it for any job with a future start time; a
  reason that needs you to act, such as missing material, is kept.
- Multi-select: the floating action bar is redesigned (#414). A lead block
  shows the selected count and the exit button, actions are icon-over-label
  tiles with destructive ones (Stop, Delete, Cancel) tinted red and set apart at
  the end, and on the Printers page Select all / by state / by location now live
  in one Select menu with Clear HMS and Clear Bed under More. On phones the bar
  is a full-width card whose actions scroll sideways.
- Printers: the Printers page and the kiosk now agree on which printers are
  idle and which are waiting for a plate clear (#408). Both use one rule: a
  printer is "finished" (the kiosk's "Clear plate") while its plate is waiting
  to be cleared, even if it power cycled back to idle, and "idle" only when it
  is connected, in service, not printing, preparing or heat soaking and not
  waiting. The
  summary says "idle" instead of "available", idle uses the kiosk's muted
  grey instead of green (offline is the same grey as a hollow ring, so the two
  are told apart by shape), a printer in maintenance mode is no longer counted
  as idle, and with plate-clear tracking turned off the kiosk and the bulk Clear
  Bed button no longer treat a stale plate-clear flag as waiting.
- Printers: "Finished" now means a job has ended and its plate is waiting to be
  cleared, and the printer returns to "Idle" once the plate is cleared (#406).
  Printers used to read "Finished" for as long as the printer itself reported
  its finished state, which can be hours after the bed was emptied. The status
  on each card, the summary at the top of the page, the status filter, grouping
  and the select-by-state menu, the print dialog's printer list and the stream
  overlay all follow the same rule, and a cancelled or failed print still waits
  for its plate. With plate-clear tracking turned off, a printer goes straight
  to "Idle" when a job ends.
- Loading icon: the three layers now draw one after another in the built app.
  They were showing fully drawn from the start with only the nozzle moving
  (#404). The Queue page and its Timeline tab, the Printers, Archives and Stats
  pages, the Camera Tokens page, the sign-in and setup loading screens, the
  stream overlay, the System Info health panel and the AMS and heater history
  charts now show the icon while loading instead of plain "Loading..." text.
- Multi-select: every bulk-selection surface now works the same way as the
  Printers page. No selection checkboxes show on items by default; a
  multi-select icon in the page's header controls (beside its filters) turns on
  select mode, which shows a checkbox over each selectable item and an action
  bar at the bottom of the screen with the count and that page's actions. The
  icon, the bar's close button and Esc leave select mode. This covers Printers,
  History, K-Profiles, Files, Queue, Inventory (table view), Files → Trash, the
  Spool and Color catalogs, and the on-printer file browser (#394). Files cards
  and rows, and Queue jobs, are no longer selectable outside select mode. On
  the Files page the search and filter bar no longer has its own panel
  background, and the search box now takes the full free width.
- Queue: the Timeline now shows a job that targets a printer model on the
  printer it would be dispatched to (#383). Three one-hour jobs for "Any P1S"
  with two idle P1S printers show two running side by side and one after, and
  "All prints estimated done by" uses the latest projected finish. Jobs fit
  into the idle time around scheduled jobs on each printer. A job that cannot
  be printed yet, such as one waiting on a missing material, is drawn on the
  printer it could go onto, at the earliest it could start, as a dashed purple
  bar with the reason. Bars use the same colours as the Queue tab: green for
  printing, purple for blocked and neutral for scheduled and queued jobs.
  A job no printer can take (every printer of its model deactivated, or none in
  its target location) is shown on a "No eligible machine" line, and a job
  blocked on a specific printer is drawn on that printer. Short jobs stack in
  rows instead of overlapping at wide zoom levels.
  The Timeline also has a new look: a 6h, 12h, 24h and 48h zoom (12h by
  default), bars titled with the job name rather than the printer, a status
  line on each printer lane (printing until, next job, or idle), outlined grey
  jobs, a legend and a labelled Now marker. A deactivated printer's line is
  muted and marked Deactivated instead of looking like idle capacity.
- Queue: the alert icon beside a job's waiting reason (such as "Busy: P1S - 2")
  or filament-short message is now vertically centred on its text instead of
  sitting slightly low (#397).
- Queue: the Queue and History tabs now have a search bar, in the same place and
  style as the Printers page. It matches the job name, printer and the user who
  queued it, works together with the printer, status and location filters, and
  shows a "no jobs match" message with a **Reset search** button (#401).
  Bulk actions, drags and **Clear History** act only on the jobs you can see, so
  a search or filter never cancels or deletes hidden jobs; hidden selections are
  kept and counted as "hidden by filters".
  Manual reordering is switched off while a search is active, so hidden jobs
  cannot be pushed out of order.
- Queue: a staged job that is short on filament now shows the "Insufficient
  filament" message and the Start button on one footer line instead of two
  stacked strips (#395).
- Files: file cards are now selected only from their checkbox, so clicking a
  card no longer selects it by accident. A selected checkbox shows a tick
  instead of a dot, and printable files have a green **Print** button beside
  the kebab menu (#388).
- Maintenance: each printer's Status view now has a maintenance mode button, an
  icon just left of **Log a repair** (#379). It is grey normally and turns blue
  while the printer is in maintenance mode, and its tooltip reads **Enter** or
  **Exit maintenance mode** to match. Operators can take a printer out of
  service, or bring it back, without leaving the Maintenance page. It needs the
  printer-edit permission and asks for confirmation before interrupting a print,
  as on the Printers page.
- UI: the loading indicator is now a small print animation (#386). A nozzle lays
  three layers down from the bed upwards, replacing the spinning three-quarter
  circle. It follows the accent colour setting, and shows a gentle pulse instead
  of moving when reduced motion is requested. The Printing card on the System
  Info page now uses the printer icon rather than a spinner glyph.
- Archives: a card's 3MF preview image is now shown in full instead of being
  cropped to fill the thumbnail area (#378). The preview keeps its aspect ratio
  and its transparent background, so the whole print stays visible.
- Queue: the History tab is now a single list with one row per job instead of a
  multi-column grid, using the same card as the active queue: the outcome
  in a coloured status gutter and the failure or skip reason in a footer
  strip (#382).
- Printers: a firmware update is only flagged as available once Bambu Lab has
  published the file (#376). Bambu announces a release a little before the
  download is ready, which previously turned the health marker amber with an
  update that failed with "Firmware file for … is not available". The
  announced version still shows in the update dialog's version list as
  unavailable until its file appears.
- Queue and Kiosk: a job waiting for something that clears by itself is no
  longer purple (#373). Purple now only marks a wait a person has to act on, such
  as a missing material or filament. A job waiting for its printer to finish, for
  an upload slot or for AMS drying stays a neutral Waiting line, with the reason
  still shown in its footer. The queue API reports this as a new
  `waiting_needs_action` field on each queue item.
- Printers and Queue: counts now pluralise properly (#370). A printer's queue
  line reads "3 prints in queue" rather than "3 print in queue", and the Queue
  page reads "3 items" and "Edit 3 Items", and plate objects read "3 objects",
  rather than the singular form for every count. The i18n check now rejects the
  `_plural` suffix, which the installed i18next ignores.
- Maintenance: the Status tab now has a machine rail on the left with **All
  machines** at the top (#368). All machines is one to-do list across every
  printer, ordered by how close each task is to being due and split into
  Overdue, Due soon and On track bands, with a countdown, usage meter and Mark as
  Done button on each row. Needs attention hides the on-track tasks, and a long
  on-track list collapses to eight rows. Picking a printer shows its lifetime
  print time, jobs and filament changes (print time stays editable) and its tasks
  grouped by status, with each task's last-done date and enable switch, plus a
  Log a repair button that opens the log form for that printer. The Log tab is
  now a list grouped by month, with the entry and a one-line note, printer,
  scheduled or unscheduled badge, hours, jobs or changes at the time, and who
  recorded it; the entry type filter is a segmented control.
- Maintenance: the due and warning counts on the Printers page now pluralise
  properly ("3 items due" rather than "3 item due", "4 warnings" rather than
  "4 warning") (#368). The Maintenance page's overdue and due soon totals are now
  counted from the tasks it lists, so they always match the rail and the rows,
  and each task's last-done date follows the date format chosen in Settings.
- Queue: a finished or failed job now stays in the Queue tab as a yellow
  **Clear plate** line, with the hand icon, until its printer's plate is marked
  cleared (#366). The line has a Mark plate as cleared button, names the next
  job for that printer, and is hidden when plate-clear confirmation is off.
- Queue and Kiosk: colour now means a person needs to act, with green for
  printing (#364). Green is printing and heat soak, orange is paused, yellow is
  a plate waiting to be cleared and purple is waiting on something (material not
  available, a staged job waiting for a manual start, or short of filament).
  Everything else is the neutral card colour, including scheduled and
  dispatching jobs, which need nothing from you. Printer names, print option
  icons and the kiosk Queued and idle printer cells are neutral too, and a
  paused job's progress bar is orange. A staged job's gutter now says Staged.
- Queue and Kiosk: printing and queued jobs are now split into two groups with
  headings and counts, **Printing** and **Up next**, so what is running is easy
  to tell apart from what is waiting (#362). Printing includes paused and
  heat-soaking jobs, and on the kiosk the printers waiting for their plate to be
  cleared. Up next lists pending, scheduled, waiting and staged jobs in queue
  order. A heading is hidden when its group is empty. The Printing and Queued
  counts above the Queue page list now match the headings, so a job being
  dispatched counts as printing.
- Kiosk: the kiosk now matches the Print Queue page (#359). The Printers strip
  and the separate Active jobs section are gone, replaced by one read-only list
  that uses the same job lines as the Queue page, so printing, paused,
  heat-soaking, waiting, scheduled and pending jobs share its status colours and
  footers (progress, ETA, layers, pause reason, waiting reason). Jobs are ordered
  plate clear, paused, printing, then queue order. A row of counts under the logo
  summarises the fleet, a printer waiting for its plate to be cleared gets a
  pulsing line at the top of the list, and idle printers are named in a footer.
- Printers: paused prints are now orange across the Printers page, camera wall, kiosk and bulk toolbar. A paused printer shows a pause icon beside its name, its progress bar turns orange, its card and camera tile get an orange border and glow, and its row gets an orange background in the list view (#335).
- Queue: paused prints are now orange instead of sharing the yellow used for scheduled jobs, and the job card footer shows why the print paused (filament ran out, paused by user, front cover removed, nozzle or bed temperature fault) when the printer reports it (#335).
- Stats: each print now records the filament it actually used. A job sliced for
  black PLA but overridden to blue PLA shows as blue, and a spool tracked in
  inventory takes precedence over both the slice and the override. Only the
  plate that was printed counts, so multi-plate files no longer list every
  plate's filaments, and stopped prints keep their override. Prints without a
  queue override or tracked spool are unchanged (#340).
- Queue: removed the Shortest Job First (SJF) toggle (#339). The queue now has
  one scheduling policy and always follows the saved queue order, so you can
  reason about what prints next from the order you see. Installs that had SJF
  enabled switch to this automatically on upgrade; queued jobs keep their
  positions and print-time estimates. Reordering and Timeline estimates are
  unchanged. The `queue_shortest_first` setting and the `been_jumped` queue
  field are no longer part of the API.
- History: the User filter is now hidden for people who can only see their own
  prints, since there is no one else to filter by. It also no longer requests the
  user list for them, and a user filter saved earlier is dropped instead of
  silently hiding prints (#328).
- Archive: the recorded print name is now read-only (#329). The Edit Archive
  dialog shows it as text instead of an input, and the archive update API
  (`PATCH /api/v1/archives/{id}`) ignores a `print_name` it is sent, so an entry
  stays easy to match to the print that produced it. Existing names are kept as
  stored. Notes, tags, project, status and the other fields stay editable. To
  give a print a more useful name, use Save to Files and rename that copy.
- UI: dropdowns in forms now match the height of the text fields beside them.
  They were forced to the compact toolbar height (32px) and sat visibly shorter
  than neighbouring inputs. Dropdowns that don't set their own padding, such as
  those in toolbars, keep the compact size.
- Maintenance: tasks can now be due after a number of filament changes (#337).
  Pick "Filament Changes" as the interval type when adding or editing a task, or
  override a single printer's interval. A filament change is a filament load
  defined in the sliced file: the first load of each job plus every change
  after it, including colour changes painted within a layer. Cutter use and
  manual spool swaps are not tracked, so choose an interval that suits your
  printer. Each card shows the changes left (or overdue), and completing a task
  records the printer's change count in its history and the maintenance log. A
  print that stops early counts only the loads it reached. Changes are read
  from the archived print's 3MF, so a job whose file can't be read isn't
  counted. Existing printers start from their archived prints (an estimate: a
  completed run counts every load, any other run counts its initial load only).
- Maintenance: tasks can now be due after a number of finished print jobs, not
  just print hours or calendar days (#337). Pick "Print Jobs" as the interval
  type when adding or editing a task, or override a single printer's interval.
  Each card shows the jobs left (or overdue), and completing a task records the
  printer's job count in its history and the maintenance log. Every finished
  print counts, whatever its outcome, including jobs with no archive. Existing
  printers start from the number of runs already in their print log (a lower
  bound, since jobs that were never archived weren't recorded). A task switched
  to "Print Jobs" counts from the printer's lifetime total until it is next
  marked as done.
- Queue: tidied the page chrome around the job cards (#347). The Printing and
  Queued section headings are gone, so printing and queued jobs form one list.
  Filters, the List / By Printer toggle, sort, SJF and Select All now share a
  single toolbar line, and the layout toggle uses the same segmented control as
  the Inventory page. The empty state sits on the page background instead of in
  a dashed card.
- Queue: redesigned the job card. A full-height status gutter (Waiting,
  Printing, Pending, Scheduled and so on) replaces the status pill and doubles
  as the drag handle for pending jobs, where the icon swaps for a grip on hover.
  The selection checkbox now appears on the thumbnail on hover (and stays on every
  card once something is ticked). Edit is no longer a button: click the job name
  or the card. Cancel is the only action button. Staged jobs show Start in the
  footer strip beside the waiting reason, and option badges are now icons with
  tooltips. On mobile, tapping a card opens the editor and the checkbox is always shown.
- Archive is now a record of prints only. Remove `POST /archives/upload` and
  `POST /archives/upload-bulk`, which created Archive entries for files that
  were never printed, along with the unused `UploadModal` and its API client
  methods, and the `archives:create` permission, which guarded nothing else.
  Add files to Files with `POST /library/files`, or print them via the Queue.
  Existing `archives:create` grants on custom roles are removed on startup (#232).
- Add a Grove-managed Temporary Files folder (#237). Direct uploads from a
  printer card and Queue → Add Job land there instead of the root of Files,
  and are removed once sent to a printer or after 7 days unused
  (configurable). Move a file out to keep it. On first start, root-level Files
  whose only queue history is cancelled or failed direct-upload jobs are
  moved in. API: `POST /library/files` gains `temporary=true`, and
  `cleanup_library_after_dispatch` is no longer accepted on `POST /queue/`.
- Files: each file's menu now offers Move.
- Remove the retired `POST /archives/{id}/reprint` endpoint, which only returned
  `410 Gone`. Reprint an archive by creating a queue item with `POST /queue/`;
  nothing in the frontend called the old route (#193).
- Restore the print workflow from `ee00437`, retaining queue-item retargeting
  (#186), direct Queue upload (#188), frontend dependency security fixes
  (#210), live Print/Queue labels (#213), and count-based Archive retention
  (#199). The Files/Archive split (#189) and subsequent lifecycle changes are
  excluded from this candidate.
- Keep the existing Queue history, pending/skipped states, configured print
  Auto Off cooldowns, and interrupted heat-soak shutdown recovery.
- Archive retention protects waiting/active reprint sources and the persisted
  plate-clear Archive. Count-policy changes require an explicit Apply after
  preview; age-based retention remains the default.
- Data migrated by the withdrawn development lifecycle is not downgraded.
  Use a fresh test database or a compatible backup; see UPDATING.md.

## 1.0.0

Grove Control 1.0.0 is the stable release line.

### Upgrade notes

- Stable Docker images are published as `latest` and `1.0.0`; the stable tag
  has no `v` prefix.
- Development images use the separate `dev` tag and should not be used for
  production data.
- Existing Grove Control SQLite and PostgreSQL databases run the current
  schema migrations automatically on application startup.
- Create and download a backup before upgrading, and keep it until the new
  installation has been verified. Backups include the database and application
  data; explicitly configured environment secrets must be saved separately.

### Compatibility

- `TZ` defaults to `UTC` in Compose and in the application. Set an IANA timezone
  in the Docker Compose `.env`; source/native installs must export `TZ` in the
  process or service environment for local scheduled times such as scheduled
  backups.
- `DEBUG=false` is the safe default. Set it to `true` only for temporary
  diagnostics because it also enables SQLAlchemy engine logging; use
  `LOG_LEVEL=DEBUG` for application debug logs without SQL query echoing.
- BambuBuddy-to-Grove Control database conversion and queue-table rebuilding
  remain explicit, SQLite-only recovery operations. They are not part of a
  routine 1.0.0 upgrade and can discard transient queued/runtime state.
