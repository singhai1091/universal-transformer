# Docker: the container image and a single-server install

| File | What it is |
|---|---|
| `Dockerfile` | The Parley image. One image for every role: web, worker and database upgrade. |
| `entrypoint.sh` | The commands the image understands (installed as `parley` in the image). |
| `docker-compose.yml` | Parley on one server: pilot, UAT, or a departmental or branch installation. |
| `docker-compose.dev.yml` | For developers: Parley with PostgreSQL, Kafka and RabbitMQ, built from the checkout. |

Settings come from `../config/parley.env` (copy `../config/parley.env.example`).

## The image

Build it from the repository root:

```
docker build -f deployment/docker/Dockerfile -t parley:1.1.0 --build-arg PARLEY_VERSION=1.1.0 .
```

- Base: `python:3.12-slim`. To use your registry's approved copy, add `--build-arg PYTHON_IMAGE=registry.bank.local/python:3.12-slim`.
- It runs as user 10001 in group 0, never as root. OpenShift's random user ids work, because `/data` belongs to group 0.
- The root filesystem can be read-only. Parley writes only to:
  - `/data/integrations`: integration configurations, which change when a change is approved
  - `/data/files`: file-exchange folders
  - `/tmp`: OCR working files
- Tesseract OCR is included, with language packs for English, French, Thai, Greek, Arabic and Chinese (Simplified
  and Traditional). Add others in the Dockerfile if you read scanned documents in more scripts.
- There's a health check (`/health`), and labels with the version and commit.

### Commands

| Command | What it does |
|---|---|
| `web` (default) | The API and screens: `WEB_CONCURRENCY` processes on `PORT` (8000). |
| `worker` | Kafka and RabbitMQ consumers. Only needed if integrations read from queues. |
| `db-upgrade` | Upgrades the database to this release, then exits. |
| `db-status` | Shows the database's version. Exits with code 1 if it needs an upgrade. |
| `db-sql --dialect oracle --from 0001` | Writes the upgrade SQL for a DBA. |

Example: `docker run --rm --env-file ../config/parley.env parley:1.1.0 db-status`

## One server with Docker Compose

```
cp ../config/parley.env.example ../config/parley.env     # fill it in: database, keys, admin password
cp /path/to/parley-licence.json ../config/                # the licence from Parley (or set PARLEY_LICENCE_FILE)
docker compose up -d                                      # database of your own (UT_DATABASE_URL)
```

Or with a PostgreSQL container on the same server (pilots and UAT). Set `POSTGRES_PASSWORD`, and set
`UT_DATABASE_URL=postgresql://parley:<same password>@postgres:5432/parley` in `parley.env`:

```
POSTGRES_PASSWORD=<choose> docker compose --profile bundled-db up -d
```

Add `--profile queues` to start the queue worker as well.

**On every start:**
1. `db-upgrade` runs once and exits.
2. Only then `web` starts, with `UT_DB_AUTO_UPGRADE=off`.

**Hardening:**
- The containers run read-only, with no Linux capabilities and `no-new-privileges`.
- Logs rotate at 5 × 50 MB.
- Parley listens on `127.0.0.1:8000` only. Put your TLS reverse proxy (nginx, F5, HAProxy) in front of it.
  To listen on another address, set `PARLEY_BIND`.
- Set `FORWARDED_ALLOW_IPS` to the proxy's address.

**Upgrading:** load or pull the new image, set `PARLEY_IMAGE`, then run `docker compose up -d`. Take a database
backup first; the upgrade step runs before the new version starts.

**Data:**
- The `parley-data` volume holds the integration configurations and file folders.
- `postgres-data` holds the bundled database.
- Back up both (see `../docs/BACKUP_AND_RESTORE.md`).

## Tested

- Every command of `entrypoint.sh` was run against SQLite and PostgreSQL 16, including 4 web processes
  starting together on a new database.
- Both Compose files pass `docker compose config`, and the Dockerfile passes BuildKit's checks.
- The image itself is built and smoke-tested by GitHub Actions (`.github/workflows/deployment.yml`): read-only,
  non-root, health check, `db-status`. Parley's build workspace can't reach Docker Hub.
