# Parley installation guide

For the bank's infrastructure, database and security teams. It covers what to prepare, which route to take,
and what to check before go-live. Each route's step-by-step instructions are in its own folder.

## 1. Choose the route

| Your environment | Route | Instructions |
|---|---|---|
| Kubernetes or OpenShift | Helm chart | `../kubernetes/README.md` |
| Linux servers without Kubernetes | systemd services | `../vm/README.md` |
| One server: pilot, UAT, or a departmental or branch installation | Docker Compose | `../docker/README.md` |
| No internet in the target network | Offline bundle first, then one of the above | `../offline/README.md` |

## 2. Prepare

| Item | What is needed |
|---|---|
| Database | PostgreSQL 13+, Oracle 19c+ (AL32UTF8) or SQL Server 2019+ (a UTF-8, case-sensitive collation). An empty schema; ideally a schema owner and a separate application user. See `../database/README.md`. |
| Compute | See `SIZING.md`. Start with 2 vCPU and 4 GB per web instance. |
| Storage | A small persistent volume (5 GB to start) for integration configurations and file-exchange folders. |
| TLS | A reverse proxy or ingress that terminates HTTPS. Parley listens on plain HTTP port 8000 inside your network. |
| DNS | A name for Parley, e.g. `parley.bank.example`. |
| Identity | Optional: an OpenID Connect provider (Entra ID, AD FS, Okta, Keycloak, Ping) for single sign-on. |
| E-mail | Optional: an SMTP relay for alerts. |
| Secrets | A secret manager (Vault, AWS Secrets Manager, Azure Key Vault), or Kubernetes Secrets / a root-only settings file. |
| Licence | The licence file from Parley (`parley-licence.json`). Parley does not start without it. |
| Keys | Generate `UT_SECRET_KEY` (32+ random characters) and `UT_DATA_KEY` (32+ random characters), and store both safely. See `BACKUP_AND_RESTORE.md`. |

**Network, inbound:** users and partner systems reach the proxy on 443. The proxy reaches Parley on 8000.

**Network, outbound from Parley:**
- the database
- the partner and internal APIs your integrations call
- Kafka or RabbitMQ, if used
- SMTP
- the secret manager
- the identity provider

Parley needs nothing on the internet (see `DATA_RESIDENCY.md`).

## 3. Install

Follow the route's README. All routes share these steps:

1. Put the licence file in place: `/etc/parley/parley-licence.json` (plain servers), `../config/parley-licence.json`
   (Docker Compose), or a Kubernetes Secret: `kubectl create secret generic parley-licence
   --from-file=parley-licence.json`. Parley checks it offline and does not start without a valid one; when it ends,
   Parley stops processing until the renewal is uploaded in Admin › Licence or the file is replaced.
2. Fill in the settings (`../config/parley.env.example` lists every one). Passwords and keys go in a secret
   store or a root-only file.
3. Prepare the database. Either Parley upgrades it (`db-upgrade` step), or the DBA runs
   `../database/sql/<database>/<release>_install.sql`, then `grants_app_user.sql`.
4. Start Parley.

## 4. Check after installing

- [ ] `parley db-status` says **up to date**. Admin › About shows the release and the database version.
- [ ] Sign in as `admin` with `UT_INITIAL_ADMIN_PASSWORD`. Change the password, then set up two-factor authentication.
- [ ] Admin › About shows no warning about the data key (i.e. `UT_DATA_KEY` is set).
- [ ] Admin › Settings › Secrets: every secret the integrations name is found.
- [ ] Create users or connect single sign-on, and give roles. Keep `admin` for administrators only.
- [ ] Set message retention (Admin › Settings) to your policy. By default messages are kept until deleted.
- [ ] Alerts: add an e-mail or webhook alert rule and send a test.
- [ ] Load one integration through Approvals (maker and checker), send a test message, and see it in Messages.
- [ ] Take a first backup and test a restore (`BACKUP_AND_RESTORE.md`).
- [ ] Scanned documents in other scripts: the image and `install.sh` include the Tesseract language packs for
      French, Thai, Greek, Arabic and Chinese (Simplified and Traditional). On servers installed another way, install
      `tesseract-ocr-fra`, `-tha`, `-ell`, `-ara`, `-chi-sim`, `-chi-tra` (RHEL: `tesseract-langpack-*`); a missing
      pack is named in the error. The fonts for generated PDFs (Noto, SIL Open Font Licence) ship with Parley.
- [ ] Incidents (Admin › Settings › Incidents): choose Parley only, or also Jira, ServiceNow or a webhook; add Teams
      rules for the channels that should hear about fatal and critical incidents; set Parley's address for links;
      press Test for each tool and rule.
- [ ] Work through `HARDENING_CHECKLIST.md`.

## 5. Go-live

- [ ] The integrations to go live have signed-off specifications, and their running configuration matches
      them (Data maintenance › Quality checks › Compliance).
- [ ] Regression tests passed for the final changes.
- [ ] The nightly compliance check and the monthly health report are switched on, with alert rules.
- [ ] Monitoring watches `/health` and the alert rules reach the operations team.
- [ ] The upgrade and rollback steps (`UPGRADE_GUIDE.md`) are known to the team running Parley.
