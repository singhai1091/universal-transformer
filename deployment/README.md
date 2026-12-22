# Deploying Parley

Everything needed to install, upgrade and run Parley in a customer's own environment: database scripts,
container image, Kubernetes, plain servers, offline (air-gapped) installs, and the guides.

The application code is in `app/`. This folder is only about getting it running.

## Start here: choose how to install

| Your environment | Use | Folder |
|---|---|---|
| Kubernetes or OpenShift | Helm chart | `kubernetes/` |
| Servers without Kubernetes (RHEL, Ubuntu) | systemd services | `vm/` |
| One server: pilot, UAT, or a departmental or branch installation | Docker Compose | `docker/` |
| No internet access | the offline bundle, then any of the above | `offline/` |

Every route uses the same database steps (`database/`) and the same settings (`config/`).

Read `docs/INSTALLATION_GUIDE.md` first. It says what to prepare and points to the right route.

## Folders

| Folder | What is in it | Status |
|---|---|---|
| `database/` | Upgrade scripts, ready-to-run SQL for PostgreSQL, Oracle and SQL Server, tools | ✅ ready |
| `docker/` | Container image and single-server Docker Compose | ✅ ready |
| `kubernetes/` | Helm chart for Kubernetes and OpenShift, with examples | ✅ ready |
| `vm/` | Install, upgrade, rollback and systemd services for plain servers | ✅ ready |
| `offline/` | Builds and checks the air-gapped bundle | ✅ ready |
| `config/` | Example settings, every value explained (`parley.env.example`) | ✅ ready |
| `docs/` | Installation, upgrade, backup and restore, sizing, hardening, data residency | ✅ ready |

## Rules for this folder

- **No real values:** no passwords, keys or hostnames anywhere here. Only secret names and placeholders.
- **A README in every folder** says what is in it and in which order to use it.
- **Generated files say so in their first lines.** Change their source and regenerate; don't edit them.
