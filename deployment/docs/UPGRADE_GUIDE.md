# Upgrading Parley

## Before every upgrade

1. Read the release notes (Admin › About, or `app/release_notes.yaml`), especially **Upgrade notes**.
2. Check what the database upgrade will do:
   `parley db-sql --dialect postgresql --from <current version>` (or `--dialect oracle`).
   The database's current version is shown by `parley db-status` and in Admin › About.
3. Take a database backup and a copy of the data volume (`BACKUP_AND_RESTORE.md`).
4. Air-gapped: build and verify the new bundle (`../offline/README.md`).

## The upgrade

| Route | Steps |
|---|---|
| Kubernetes / OpenShift | `helm upgrade parley <chart> -f my-values.yaml --set image.tag=<new>`. The upgrade Job runs first; the new pods start only if it succeeds. |
| Plain server | From the new release's folder: `sudo ./deployment/vm/install.sh` (add `--wheels …` offline). It installs next to the old release, upgrades the database, switches and restarts. |
| Docker Compose | Load or pull the new image, set `PARLEY_IMAGE`, then `docker compose up -d`. `db-upgrade` runs before `web`. |

If the DBA runs the database changes:
1. Run `../database/sql/<database>/<old>_to_<new>_upgrade.sql`, or the output of `db-sql`, as the schema owner.
2. Run `grants_app_user.sql` again.
3. Upgrade the application with its automatic database step turned off:
   - Helm: `database.upgradeJob: false`
   - plain server: `install.sh --no-db-upgrade`
   - Compose: start only `web`

## After the upgrade

- [ ] `parley db-status` says **up to date**, and Admin › About shows the new release.
- [ ] Send a test message through one integration.
- [ ] The nightly compliance check finds no new drift the next morning.

## Rolling back

- **The database change can't be undone automatically.** Parley refuses to run on a database newer than itself.
- So, to go back to the old release:
  1. restore the database backup taken before the upgrade
  2. then switch the application back:
     - Helm: `helm rollback parley`
     - plain server: `sudo ./deployment/vm/rollback.sh`
     - Compose: the previous `PARLEY_IMAGE`
- If the upgrade had no database change (same database version in the release notes), only the application
  needs to be switched back.
- Messages processed by the new release after the backup are lost by a restore. Plan a short freeze, or
  resend them from the senders.
