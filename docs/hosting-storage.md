# Hosting and data storage

Free-Ares keeps everything in one directory (`--data-dir`, `/data` in the
container). That directory is the product's state: losing it loses the
projects, the run history and the E2B free-hour meter. This page maps the data,
explains what each hosting option does to it, and gives the migration and
backup procedures.

## What is stored

| Path | Contents | Rebuildable | Must survive a redeploy |
|---|---|---|---|
| `freeagent.db` (+ `-wal`, `-shm`) | users, sessions, projects, runs, events (the run log), messages, settings | no | yes |
| `projects/<id>/workspace/` | user files plus `.freeagent/platform/{state.json,memory.jsonl,transcripts/}` | no | yes |
| `trash/<id>/` | soft-deleted projects; nothing ever purges them | no | yes |
| `telegram-state.json` | per-chat project and run pointers of the bot | no | yes |
| `cloud/budget-e2b.json` | E2B free-hour meter and the last sandbox id | no | yes — a reset meter lets the app overrun the free allowance |
| `ai/journal.db` | one row per model request: provider, tokens, cost, status | no | yes (audit) |
| `ai/health.json` | provider health counters | yes | no |
| `quota.json` | daily request counter | yes (resets daily) | no |
| `cache/models*.json` | model catalogues | yes | no |
| `admin-password.txt` | generated admin password, mode 0600 | no (the hash lives in the DB) | secret: keep it in the platform secret manager |
| `server.log` | stdout of a manually started server | n/a | no |

A project's `.freeagent/cloud.json` records its E2B sandbox id and provider.
Losing it orphans a paused sandbox on the provider side; nothing breaks, but the
sandbox is no longer found.

## Why the free Render plan cannot hold this data

Render's free web services have an ephemeral filesystem and cannot attach a
persistent disk. Files are lost on every deploy, restart and idle spin-down
(15 minutes without traffic), so a free instance loses the database, the
projects, the run history and the E2B meter. Free Postgres is not an
alternative either: it expires 30 days after creation.

`render.yaml` is therefore a **demo** blueprint. It says so in its header.

## Blueprints

| File | Plan | Storage | Use |
|---|---|---|---|
| `render.yaml` | `free` | ephemeral | demo, evaluation, UI review |
| `render.production.yaml` | `0.5c-512mb` | 5 GB disk at `/data` | real projects |

The production blueprint is inert: Render only reads `render.yaml` at the
repository root. To use it, copy it over `render.yaml` on a dedicated branch and
point a Blueprint at that branch, or paste its contents into *New > Blueprint*.
Creating the service starts billing (about $7/month plus $0.25/GB/month for the
disk).

A disk pins the service to a single instance and disables zero-downtime
deploys. After the first deploy, confirm the server can write to `/data`: the
image creates `/data` owned by the `app` user, and a root-owned mount would stop
the database from being created. Check the deploy log and `/api/health`.

## Free external storage: what works and what does not

Works — as a **backup target**:

- Cloudflare R2 or Backblaze B2, both with a 10 GB free tier at the time of
  writing. Object storage is a fine place for finished backup directories.
- For the database, either `scripts/backup.py` snapshots or Litestream
  (continuous WAL shipping). Litestream needs a Dockerfile change only: install
  the binary and use `litestream replicate -exec "python -m freeagent serve ..."`
  as the entrypoint, with `LITESTREAM_*` pointing at the bucket.
- Encrypt before upload: the backup holds password hashes, session tokens and
  the admin password file. R2/B2 server-side encryption plus a private bucket
  and a scoped token are the minimum; client-side encryption (age) is better.

Does not work — as **primary** storage:

- SQLite needs POSIX locking and a local WAL. Object storage has no rename,
  append or lock semantics, and mounting a bucket as a filesystem (s3fs,
  goofys) corrupts SQLite under concurrency.
- The terminal, the file API, the platform verification and the cloud sync all
  read and write project files through the filesystem (`SafeRoot`, `TerminalSandbox`).
  Putting those files behind object storage means a storage abstraction across
  the whole engine — not a minimal change.
- Moving the database to Postgres (Render Postgres expires on free, Neon and
  Supabase are free but small) means rewriting `server/db.py` and every query.

Free hosting with a real disk: an Oracle Cloud Always Free VM (200 GB block
storage) running the Docker image, or any home server. Free tiers of the
container platforms that do not give a durable volume have the same problem as
Render free.

## Migration plan

1. **Now** — keep `./data` on a volume and take backups with `scripts/backup.py`
   (see below). Nothing else changes.
2. **Production** — deploy `render.production.yaml`: the data directory moves to
   the disk, no code change, no schema change.
3. **Backups** — run `scripts/backup.py` on a schedule and copy the result to
   R2/B2. On Render that is a cron job (paid) or an external scheduler; for the
   database alone, Litestream in the image gives continuous replication.
4. **Only if multi-instance is ever needed** — introduce a storage layer and
   move project files to object storage. This touches `api_files`, the terminal
   sandbox, the platform verification and the cloud sync; treat it as a separate
   project, not as part of a hosting move.

Rollback at any step is the restore procedure below.

## Backup and restore

`scripts/backup.py` snapshots the databases through the SQLite online backup
API (consistent while the server is writing), copies the project trees with
symlinks preserved, and writes a manifest with checksums and table counts.

```bash
python scripts/backup.py --data-dir ./data --out /backups/fa-2026-12-08
python scripts/backup.py --check /backups/fa-2026-12-08
rclone copy /backups/fa-2026-12-08 r2:free-ares-backups/fa-2026-12-08
```

The backup skips `cache/` and logs, and stores the database as a single file
(journal mode `DELETE`, no WAL sidecars), so a restore is a plain copy.
`--no-secrets` leaves `admin-password.txt` out; the login still works because
the password hash is in the database and `FREEAGENT_ADMIN_PASSWORD` is the
source of truth.

Restore:

```bash
systemctl stop free-ares            # or scale the service to zero
cp -a /backups/fa-2026-12-08/{freeagent.db,projects,trash,cloud,ai,telegram-state.json,quota.json} /data/
rm -f /data/freeagent.db-wal /data/freeagent.db-shm
systemctl start free-ares
curl -fsS http://127.0.0.1:8000/api/health
```

## Verified behaviour

- Backup of the live data directory: 37 files, 236 KB, both databases report
  `integrity_check = ok`, three active projects recorded.
- Restore into an empty directory and a second server on port 12001: login 200
  with the original password, three projects with their names, a 16-entry run
  log, and `main.py` (1363 bytes) identical to the source workspace.
- The running server and the existing E2B sandbox were not touched; no model
  requests were made.
