# Updating Grove Control

This page covers upgrades to the stable Grove Control `1.0.0` release and
later. Docker Compose is the supported production install path.

## Release channels

- **Stable:** `ghcr.io/edwardchamberlain/grove-control:latest` follows the
  latest stable release. Pin the image to
  `ghcr.io/edwardchamberlain/grove-control:1.0.0` when you need a reproducible
  deployment. Stable tags use the bare `X.Y.Z` version; there is no `v` prefix.
  The matching Git source tag and GitHub Release use `vX.Y.Z`.
- **Development:**
  `ghcr.io/edwardchamberlain/grove-control:dev` is built from the `dev` branch.
  It can change without notice and is intended for testing, not production
  data.
- **Source/native installations:** use the `main` branch for the stable
  source tree. The version in `VERSION` is the source-of-truth version; source
  installations do not use a GHCR image tag.

## Before you upgrade

### Restoration candidate

The restoration candidate uses the `ee00437` print model with queue editing,
direct Queue uploads, dependency security fixes, live Print/Queue labels, and
count-based Archive retention. It excludes the Files/Archive split and the
later lifecycle migrations. Production installations still on `ee00437` do
not need a database downgrade.

This candidate does not convert databases already migrated by the withdrawn
development lifecycle. Test with a fresh database or a copy of a compatible
production backup. Keep the original data intact. Use copied data for offline
upgrade tests; use a dedicated printer or stop the production instance for
hardware checks. Do not point two running Grove instances at the same printers.

The previous development code is preserved on
`archive/dev-before-restoration-2026-10-12`. Its presence does not make the
restoration candidate production-qualified; complete the candidate checks
before releasing it through `main`.

### Backup

1. In Grove Control, open **Settings → Backup** and use **Create Backup**.
   Download the ZIP and keep a copy outside the Docker volume or application
   directory until the upgraded installation has been verified.
2. If `MFA_ENCRYPTION_KEY` is set explicitly, save that secret separately.
   Auto-generated MFA keys are included in local backup ZIPs, but environment
   variables and external database credentials are not.
3. Make sure you have enough free disk space for the backup and the new image.

The complete local backup contains the database and application data such as
archives, plate-calibration data, icons, projects, and an
auto-generated MFA encryption key when present. Scheduled backups are optional;
they write to `DATA_DIR/backups` by default and should also be copied to storage
outside the host. `docker compose pull` and `docker compose up` do not create an
application backup automatically.

## Upgrading from a version with the virtual printer

The virtual printer has been removed (#512). To send a sliced job to Grove, upload the `.3mf` file in Files; to
print straight from your slicer, connect it to the printer itself.

Take a backup before upgrading. On its first start the new version adds uploads that were still awaiting review to
History, then deletes the virtual printer's settings and its `virtual_printer/` data folder, including its
certificates. An upload whose file had already been deleted, for example with its virtual printer, is dropped and named
in the log. If another upload cannot be archived (for example, the disk is full or `virtual_printer/` is not mounted), it
is kept
and retried at the next start; check the log. The log also names any old file it could not delete, so you can
delete it by hand.

If `virtual_printer/uploads/` is gone for good, its uploads are retried at every start. To drop them, create that empty
folder in your data directory and restart.

If you shared the `virtual_printer/` folder with a native install on the same host, remove that volume from
`docker-compose.yml` before upgrading unless the native install is finished with it: the upgrade empties the folder.
Uploads still awaiting review there will not reach History, and their records may be dropped; upload those `.3mf` files
in Files afterwards.

Otherwise, once the new version has started and your uploads appear in History, tidy up your install. Do not remove the
`virtual_printer` volume before then.

- Remove the virtual printer port mappings, the `virtual_printer` volume, the Tailscale socket mount and
  `VIRTUAL_PRINTER_PASV_ADDRESS` from your `docker-compose.yml`, if you added them.
- Remove the Grove Control CA certificate from your slicer's trust store.
- The image no longer lets Grove listen on a port below 1024. If `PORT` is below 1024, choose a higher one.

## Docker Compose upgrade

The repository Compose file tracks the stable `latest` image by default. To
pin an installation, edit the `image` line before pulling:

```yaml
image: ghcr.io/edwardchamberlain/grove-control:1.0.0
```

Then update and restart the service:

```bash
docker compose pull
docker compose up -d
docker compose logs --tail=100 grove-control
```

Do not use `docker compose down -v`: removing volumes deletes the persistent
database and application data. If your Compose file is old, download the
current file to a temporary name, compare it with your copy, and merge the
needed changes while preserving your volume and environment settings:

```bash
curl -fsSL https://raw.githubusercontent.com/EdwardChamberlain/grove-control/main/docker-compose.yml \
  -o docker-compose.yml.new
diff -u docker-compose.yml docker-compose.yml.new
```

For a locally built Docker image, update the stable source checkout first and
rebuild it:

```bash
git fetch origin
git checkout main
git pull --ff-only origin main
docker compose up -d --build
```

## Source/native upgrade

There is no separate native release package. A source installation is stable
when its checkout is on `main` and its `VERSION` file reports `1.0.0` (or the
later stable version being installed). Update the checkout, refresh Python and
Node dependencies, build the frontend, and restart the application
process or service. The built frontend is not part of the repository, so the
web interface is missing until you build it:

```bash
git fetch origin
git checkout main
# Needed once, if you built the frontend while static/ was still committed:
git restore static 2>/dev/null || true
git pull --ff-only origin main
pip install -r requirements.txt
(cd frontend && npm ci && npm run build)
# Then restart according to your service setup.
```

If you update from the web interface of a version that still committed `static/`, run the `npm` line above
before restarting: that older updater reports success even when it has not built the frontend.

Use `dev` only for a development checkout. Do not point a production data
directory at an unreviewed development checkout without a current backup.

## Database migrations

Existing Grove Control databases are migrated automatically during application
startup. The startup path creates any missing tables, applies the idempotent
schema and data migrations for SQLite or PostgreSQL, and then starts the
background services. No separate migration command is required for a normal
`1.0.0` upgrade.

Keep the backup until the service starts successfully and you have checked the
printer list, archive, queue, and settings. If startup reports a migration
failure, stop the service, keep the original database and backup intact, and
review the logs before retrying. The `rebuild_database.py` and
`rebuild_print_queue.py` tools are recovery tools for specific legacy SQLite
problems, not routine upgrade steps; see the recovery notes in
[`README.md`](README.md).

An older SQLite installation that has only `bambutrack.db` is renamed to
`bambuddy.db` automatically on startup when the new filename does not already
exist. Back up the data directory before starting that upgrade.

## Timezone

`TZ` is the authoritative timezone for the container and for scheduled local
times such as local backup schedules. Grove Control stores database timestamps
in UTC and converts them for local display. The Compose default and the
application fallback are both `UTC`. For Docker Compose, set an IANA timezone
in `.env` or in the container environment when a different local timezone is
required:

```dotenv
TZ=Europe/London
```

For a source/native installation, export `TZ` in the shell or service
environment before starting Grove Control; setting it only in `.env` is not
sufficient for the native process:

```bash
export TZ=Europe/London
```

The installer scripts detect the host timezone when possible and write it to
`.env`; pass `--tz` or `-TimeZone` to override the detected value.
