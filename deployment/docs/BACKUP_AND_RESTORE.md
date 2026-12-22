# Backup and restore

Parley keeps its state in four places. Back up all four. A restore needs each of them.

| What | Where | How to back it up |
|---|---|---|
| **Database** | PostgreSQL, Oracle or SQL Server | Your standard tools: `pg_dump`/`pg_basebackup` with WAL archiving (PostgreSQL), RMAN or Data Pump (Oracle), full and log backups (SQL Server, full recovery model). Holds messages, the audit log, users, approvals, versions of every configuration, the running configurations and their XSLT files, specifications, reference tables, the format directory. |
| **Keys** | Secret manager or settings file | `UT_DATA_KEY` (and earlier keys in `UT_DATA_KEYS_OLD`) and `UT_SECRET_KEY`. Store them separately from the database backup, e.g. in the secret manager's own backup or a sealed envelope. **Without `UT_DATA_KEY`, protected fields in the backup can't be read.** |
| **Data volume** | `/data` (container) or `/var/lib/parley` (server) | File-exchange folders (`files/`), and seed files in `integrations/`. Snapshot the volume or copy the folder. |
| **Settings** | Helm values, `parley.env`, Kubernetes Secret | Keep them in your configuration management (without secrets), and the secrets in the secret manager. |

The running integration configurations and their XSLT files are in the database (`config_files`), as is every
approved version, so the database backup covers them. Only with `UT_CONFIG_STORE=files` do they live in the
integrations folder; Parley then writes the latest approved version back to the folder when it starts, so a lost
folder is rebuilt from the database (XSLT files placed there by hand are not: back them up). File-exchange folders
are not in the database.

## How often

- **Database:** continuous (WAL / archived redo) or at least daily, kept as your policy requires. The audit
  log's hash chain means a restored database can be checked: Admin › Audit › Verify.
- **Keys:** whenever they change (key rotation).
- **Data volume:** daily, or after configuration changes.

## Restore

1. Stop Parley (scale the web and worker to 0, or stop the services).
2. Restore the database to the chosen point.
3. Restore the data volume, if needed.
4. Make sure the keys are the ones in use at that point. After a rotation, the current key plus the earlier
   ones in `UT_DATA_KEYS_OLD`.
5. Start the Parley release that matches the database version. `parley db-status` tells you if they don't match.
6. Check:
   - Admin › Audit › Verify (the audit chain is intact)
   - Admin › About (no key warning)
   - open a message with protected fields; values show masked, and "Show protected values" works for
     someone allowed to use it

## Test the restore

Restore into a test environment at least twice a year and after major upgrades, using the steps above.
Record the result for your auditors; the evidence pack (Admin › Audit) does not prove restores.
