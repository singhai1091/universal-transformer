# Plain servers (no Kubernetes)

Parley on RHEL / Rocky / Alma Linux 8-9 or Ubuntu 22.04-24.04, run by systemd.

| File | What it does |
|---|---|
| `install.sh` | Installs a release, or upgrades to a new one alongside the old. |
| `rollback.sh` | Switches back to the previous release. |
| `uninstall.sh` | Removes the services and releases. Keeps settings and data unless `--purge`. |
| `systemd/parley-web.service` | The API and screens. |
| `systemd/parley-worker.service` | Kafka and RabbitMQ consumers. Optional. |
| `systemd/parley-db-upgrade.service` | Upgrades the database once (started by `install.sh`). |

## What goes where

| Path | Contents | Owner |
|---|---|---|
| `/opt/parley/releases/<version>/` | The code and its own Python environment, one folder per release | root (read-only to Parley) |
| `/opt/parley/current` | Link to the running release | root |
| `/etc/parley/parley.env` | Settings: database, keys, sign-in (from `../config/parley.env.example`) | root:parley, 0640 |
| `/etc/parley/parley-licence.json` | The licence from Parley; Parley does not start without it. Copy it here yourself | root:parley, 0640 |
| `/var/lib/parley/integrations`, `/var/lib/parley/files` | Data Parley writes | parley |

Parley runs as the system user `parley`, which can't log in and can't change its own code.

## Requirements

- Python 3.11 or later with `venv`:
  - RHEL 9: `dnf install python3.11`
  - Ubuntu 24.04: already there
  - Ubuntu 22.04: `python3.11` and `python3.11-venv` from your mirror
- Optional: Tesseract, to read scanned PDFs. `install.sh` installs it with dnf or apt unless you pass `--skip-packages`.
- A PostgreSQL 13+, Oracle 19c+ or SQL Server 2019+ database (see `../database/README.md`).

## First install

```
sudo ./install.sh                           # Python packages from PyPI (or your mirror via pip.conf)
sudo ./install.sh --wheels /path/to/wheels  # air-gapped: packages from the offline bundle
```

1. The first run creates `/etc/parley/parley.env` and stops.
2. Fill it in: database address (keep the quotes), keys, first admin password.
3. Upgrade the database:
   ```
   sudo -u parley /opt/parley/current/bin/parley db-upgrade   # or have the DBA run the SQL
   ```
4. Start Parley:
   ```
   sudo systemctl enable --now parley-web      # and parley-worker if integrations read from queues
   ```

Parley listens on port 8000 (`PORT`). Put your TLS reverse proxy in front of it, and set
`FORWARDED_ALLOW_IPS` to the proxy's address.

## Upgrade

From the new release's folder (a checkout or the unpacked offline bundle):

```
sudo ./install.sh                     # or --wheels … offline
```

It installs the new release next to the old one, then:
1. upgrades the database (unless `--no-db-upgrade`, for DBA-run upgrades)
2. switches `/opt/parley/current`
3. restarts the services

Take a database backup first.

## Roll back

```
sudo ./rollback.sh
```

This switches back to the previous release and restarts it. **The database is not changed back:** if the new
release upgraded it, restore the backup first, because Parley refuses to run on a database newer than itself.
Remove an old release with `sudo ./uninstall.sh --release 1.1.0`.

## Commands

`/opt/parley/current/bin/parley` with:
- `web`
- `worker`
- `db-upgrade`
- `db-status`
- `db-sql --dialect oracle --from 0001`

Outside systemd, the command loads `/etc/parley/parley.env` itself.

Logs: `journalctl -u parley-web -f`

## Hardening in the services

- **Runs as `parley`:**
  - no capabilities, `NoNewPrivileges`
  - private `/tmp` and devices
  - home directories hidden
- **Read-only system:** read-only except `/var/lib/parley`.
- **Restricted:**
  - network families limited to IPv4, IPv6 and Unix sockets
  - systemd's standard system-call set for services (`@system-service`)
  - kernel settings, logs and the clock protected

`systemd-analyze security` rates the web service's exposure 1.5 ("OK"). If a service fails with "Operation not
permitted" on your system, check the `SystemCallFilter` line and tell us.

## Tested

- On Linux with Python 3.13 and PostgreSQL 16, without systemd:
  - a first install, with the settings file created and its rights checked
  - a database upgrade and Parley serving as the `parley` user
  - `parley` refused when it tries to write into the code
  - upgrade to a newer release, rollback, and removing a release
- `systemd-analyze verify` passes for the unit files.
- The services themselves have not been started under systemd in Parley's build workspace.
