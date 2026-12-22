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
| `sql/<database>/grants_app_user.sql` | Read and write rights on every Parley table for a least-privilege application user. |
| `setup/` | Run once by a DBA: creates the database users (schema owner and application user). |
| `scripts/generate_sql.py` | Writes the files in `sql/`. `--check` fails if they are out of date. |
| `docs/TABLE_REVIEW.md` | What every table holds and why it is needed; the table review of 22 Dec 2026 (upgrade 0010). |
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

## Connecting

| Database | `UT_DATABASE_URL` |
|---|---|
| PostgreSQL | `postgresql://user:password@host:5432/parley` |
| Oracle | `oracle://user:password@host:1521/?service_name=PARLEY` |

Put the password in a secret manager or an environment variable, never in a file in this folder
(see Admin › Settings › Secrets). The Oracle driver runs in thin mode, so no Oracle client has to be installed.

## Least privilege: a schema owner and an application user

Banks usually keep the right to change tables away from the application:

1. A DBA runs `setup/postgresql_create_users.sql` or `setup/oracle_create_users.sql` once. These create
   `parley_owner` (owns the tables) and `parley_app` (Parley signs in as this user).
2. As `parley_owner`, run the install SQL, then `sql/<database>/grants_app_user.sql`.
3. Start Parley as `parley_app` with `UT_DB_SCHEMA=parley_owner` and `UT_DB_AUTO_UPGRADE=off`.
   `parley_app` can read and write data but can't create, change or drop tables.
4. For each upgrade: run the upgrade SQL as `parley_owner`, run the grants file again (new tables need
   rights), then start the new release.

Tested end to end on PostgreSQL 16, including that the application user is refused when it tries to create a table.

## Oracle notes

- Oracle 19c or later, character set AL32UTF8.
- JSON is kept in CLOB columns, true/false as `SMALLINT` 0/1, and times as `TIMESTAMP` in UTC. The same
  tables work unchanged after an upgrade to 23ai.
- Parley locks a row of `app_locks` (`SELECT … FOR UPDATE`) where PostgreSQL uses advisory locks, so no
  `DBMS_LOCK` grant is needed.
- An empty text is stored by Oracle as NULL. Parley never writes an empty text into a required column.

## Testing against Oracle

There's no Oracle database in Parley's build environment. To test a release on Oracle yourself:

1. Start Oracle Database Free, for example
   `docker run -d -p 1521:1521 -e ORACLE_PASSWORD=<choose> gvenzl/oracle-free:23-slim`, or use a test schema
   on your bank's 19c.
2. Create a throwaway user with `setup/oracle_create_users.sql`, or a single user with CREATE SESSION,
   CREATE TABLE and CREATE SEQUENCE.
3. Run the live checks (both install routes, data types, locks):
   ```
   UT_LIVE_DB_URLS="oracle+oracledb://parley_owner:<pw>@localhost:1521/?service_name=FREEPDB1" \
     python -m pytest tests/test_live_databases.py
   ```
4. Optional, the whole test suite on Oracle (use an empty schema):
   `UT_TEST_DB="oracle+oracledb://…" python -m pytest`

The test drops Parley's tables in the schema it is given. Never point it at a real Parley database.

## Databases set up before upgrades existed

Installations from before release 1.1.0's upgrade scripts have no version table. On the first start,
Parley adds the tables and columns of the baseline (0001) that are missing (it only adds; it never
drops or changes anything), marks the database as `0001`, then runs the later upgrade scripts as usual.
No data is touched.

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
- PostgreSQL 16: the live checks (`tests/test_live_databases.py`) and the least-privilege route.
- Oracle: the generated SQL and every table and query are checked for 19c (no `BOOLEAN` or `JSON` types,
  reserved words quoted, explicit `COMMIT`). The live checks are ready to run against Oracle (see above).
  They have not yet been run against a live Oracle database.
