# Hardening checklist

Work through this before go-live. The Helm chart, Compose file and systemd services already do the items marked
*(default)*. Check that nobody has turned them off.

## Running Parley

- [ ] Runs as a non-root user with no capabilities and no privilege escalation *(default)*.
- [ ] Read-only root filesystem; writes only to the data volume and `/tmp` *(default)*.
- [ ] `PARLEY_ENV=production` (Parley then refuses a SQLite database).
- [ ] Image from your own registry, pinned to a version tag (or digest), scanned by your image scanner.
- [ ] Logs collected centrally. Logs can contain parts of error messages, including field values from a
      failed message: treat them as confidential.

## Network

- [ ] HTTPS only, terminated at your proxy or ingress with a certificate from your CA. HTTP redirected.
- [ ] `FORWARDED_ALLOW_IPS` set to the proxy's address only.
- [ ] Parley not reachable except through the proxy. Kubernetes NetworkPolicy is on *(default)*; on servers,
      a firewall allows port 8000 only from the proxy.
- [ ] Outbound traffic limited to the database, partners, queues, SMTP, the secret manager and the identity
      provider (Helm: `networkPolicy.allowAllEgress: false` and `egressCIDRs`), plus only those you switch on: the
      Git server (Git integration), Jira, ServiceNow or the incident webhook, and the Microsoft Teams Workflows
      endpoints (Admin › Settings › Incidents).

## Database

- [ ] Parley signs in as a least-privilege application user with `UT_DB_SCHEMA`; the schema owner is used only
      for upgrades (`../database/README.md`).
- [ ] `UT_DB_AUTO_UPGRADE=off` in production; upgrades run as a separate, reviewed step.
- [ ] Connections to the database encrypted (PostgreSQL `sslmode=verify-full`; Oracle TLS / native encryption; SQL Server `encryption=require`).
- [ ] Backups encrypted and tested (`BACKUP_AND_RESTORE.md`).

## Secrets and keys

- [ ] `UT_SECRET_KEY` and `UT_DATA_KEY` set, long and random, never in Git or Helm values. Admin › About shows
      no key warning.
- [ ] Passwords and keys in a secret manager (`UT_SECRETS_PROVIDERS`), or in a Kubernetes Secret / root-only file.
- [ ] `UT_ADMIN_TOKEN` empty unless an automation needs it; if set, stored as a secret and rotated.
- [ ] A plan to rotate `UT_DATA_KEY` (`UT_DATA_KEY_ID` + `UT_DATA_KEYS_OLD`). Fix rules for character sets are
      encrypted with it and re-encrypted by the same rotation.
- [ ] Credentials for Git, Jira, ServiceNow, the incident webhook and each Teams channel kept as secrets and named
      in Admin › Settings (Parley refuses a value where a name is expected). A Teams Workflows webhook address is a
      credential: anyone holding it can post in the channel; keep it as a secret and rotate it if it leaks.

## People and access

- [ ] The first admin password changed after the first sign-in.
- [ ] Two-factor authentication required for everyone (`UT_REQUIRE_2FA=true`), or single sign-on with your
      identity provider's MFA.
- [ ] Roles given by least privilege. Makers and checkers are different people. Admin kept to a few named people.
- [ ] Session length (`UT_SESSION_HOURS`) per your policy; session cookie `Secure` (`UT_COOKIE_SECURE`).
- [ ] Protected fields set up for account numbers, national ids and other sensitive values
      (Data maintenance › Protected fields). Only named people have "Show protected values".
- [ ] AI agents (MCP) left off unless needed (Admin › Settings). If on: "Connect AI agents" given only to roles
      that need it, agent tokens short-lived and read-only where possible, `/mcp` reachable only from the networks
      the agents run in, and the agent tokens list reviewed with the users (Admin › Settings › AI agents).
- [ ] Incidents: "Work on incidents" (`incidents.manage`) only for operations roles (operators and approvers by
      default). If incidents are raised in Jira, ServiceNow or Teams: the Jira / ServiceNow account limited to
      creating and commenting in the incident project or table; Teams rules limited to the categories the channel
      needs (e.g. fatal and critical); Parley's address for links set, so tickets point back to Parley rather than
      carry detail.
- [ ] Git integration, if on: the repository private; the token limited to that repository (contents and pull
      requests); branch protection on the followed branch requiring a review and the `parley/checks` status; the
      webhook secret long and random; `/api/v1/git/webhook` reachable only from the Git server; reviewers' e-mail
      addresses in Git the same as in Parley. Reference tables with personal data: decide before exporting them.

## Governance

- [ ] Signed-off specifications required before going live (Admin › Settings), if your policy needs it.
- [ ] Regression testing set to "differences must be confirmed" (Admin › Settings › Regression testing).
- [ ] Nightly compliance check and monthly health report on, with alert rules.
- [ ] Audit log chain verified (Admin › Audit › Verify) as part of regular checks.
- [ ] Envoy: off, or switched on deliberately with the bank's own model and samples not shared (Admin › Settings › Envoy).
      Fix with Envoy on incidents runs only after a person confirms, with that person's permissions.
- [ ] Screen translations (French, Thai, Greek, Arabic, Chinese) reviewed by native speakers before people rely on
      them; message data is never translated.

## Vendor due diligence

What Parley provides for your vendor-risk and security review:

- **Software bill of materials:** `SBOM.cdx.json` (CycloneDX 1.5) in every offline bundle lists each Python package
  with its version, licence and checksum. Feed it to your own scanner (Dependency-Track, Trivy, Grype). The
  container image's SBOM, operating-system packages included, comes from the `security` workflow.
- **Vulnerability scanning:** on every change and every Monday, the `security` workflow checks the Python packages
  (pip-audit) and the container image (Trivy). Critical or high vulnerabilities that have a fix fail the build.
- **Integrity:** every file in the offline bundle has a SHA-256 checksum, optionally GPG-signed, checked by
  `verify-bundle.sh` before anything is installed.
- [ ] Scan the image and `SBOM.cdx.json` with your own tools before go-live and after each upgrade.
