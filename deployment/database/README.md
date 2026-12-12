# Database

Everything about Parley's database: the upgrade scripts, the ready-to-run SQL for DBAs, and the tools.

Supported databases: **PostgreSQL 13 or later** (recommended) and **Oracle Database 19c or later**.
SQLite is used for tests and local trials only.

## What is in this folder

| Path | What it is |
|---|---|
| `migrations/versions/` | The upgrade scripts, one per database change, numbered (`0001_baseline_1_1_0.py`, `0002_…`). The source of truth. |
| `sql/postgresql/`, `sql/oracle/` | Ready-to-run SQL generated from the scripts: `<release>_install.sql` for a new database and `<older>_to_<release>_upgrade.sql` for an upgrade. |
| `releases.yaml` | Which database version each Parley release needs. |
| `scripts/generate_sql.py` | Writes the files in `sql/`. `--check` fails if they are out of date. |
| `alembic.ini`, `migrations/env.py` | Settings for Alembic, the upgrade tool. You don't normally touch these. |

## Two ways to set up or upgrade the database

### 1. Let Parley do it (simplest)

With `UT_DB_AUTO_UPGRADE=on` (the default), Parley upgrades the database when it starts.

Or run the upgrade as its own step before starting the new version, which is what the Helm chart and
the Docker Compose file do:

```
python -m app.dbmigrate status     # the database's version and the one this release needs
python -m app.dbmigrate upgrade    # upgrade to it
```

### 2. The DBA runs the SQL (usual in banks)

1. Set `UT_DB_AUTO_UPGRADE=off` so Parley never changes the database itself.
2. Take a backup.
3. Run the file for your database and release, as the schema owner:
   - PostgreSQL: `psql -v ON_ERROR_STOP=1 -f sql/postgresql/1.1.0_install.sql`
   - Oracle: run `sql/oracle/1.1.0_install.sql` in SQL*Plus or SQLcl (statements end with `/`).
4. Start Parley. `python -m app.dbmigrate status` reports **up to date**.

If the database is older than the release and automatic upgrades are off, Parley refuses to start and
says what to run. If the database is **newer** than the release (for example after rolling the application
back), it refuses too: install the matching release or restore the backup.

To see the SQL for one step without a database: `python -m app.dbmigrate sql --dialect oracle --from 0001`.

## Databases set up before upgrades existed

Installations from before release 1.1.0's upgrade scripts have no version table. On the first start,
Parley adds any 1.1.0 tables and columns that are missing (it only adds; it never drops or changes
anything), then marks the database as version `0001`. No data is touched.

## Rules for developers

- **Every change to the tables in `app/db.py` needs a new upgrade script.** The test
  `test_upgrade_scripts_match_the_models` fails until there is one.
- Create it with Alembic's autogenerate, then read it and tidy it:
  ```
  alembic -c deployment/database/alembic.ini revision --autogenerate --rev-id 0002 -m "what changed"
  ```
- Never edit a script that has been released. Fix forward with a new one.
- A change must work on PostgreSQL **and** Oracle 19c:
  - use `dbtypes.PortableJSON` and `dbtypes.UTCDateTime`, not `JSON` and `DateTime`
  - give every `String` a length
  - quote a column whose name Oracle reserves (`ROWS`, `LEVEL`, `COMMENT`…)
  - don't rely on `BOOLEAN`, because Oracle 19c stores true/false as `SMALLINT` 0/1
- Add the release to `releases.yaml`, then run `python deployment/database/scripts/generate_sql.py` and
  commit the SQL files with the script.
- A downgrade that would lose data must raise an error that says to restore the backup.

## Tested

- PostgreSQL 16: both routes (generated SQL with psql, and `upgrade`), and the full test suite.
- SQLite: the full test suite.
- Oracle: the generated SQL is checked for 19c (no `BOOLEAN` or `JSON` types, reserved words quoted).
  Running it against a live Oracle database is part of roadmap item 10.2.
