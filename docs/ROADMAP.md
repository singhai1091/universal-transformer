# Parley roadmap: how we stand out

**Where every system meets.**
Parley turns your mapping sheets and sample files into governed, signed-off integrations
in days, not months, for organisations of any size, in any industry: from a first pilot
to a global bank's integration estate.

Big platforms (MuleSoft, Boomi, Informatica, SAP, Microsoft, IBM) and banking specialists
(Volante, Trace Financial, Bottomline, IBM Sterling ITX) all transform formats. We don't
win on "any format to any format". We win on **governance, speed from real project
artefacts, operations, regional focus and a price that scales with the customer**.

We work through this list **one item at a time**. Each item says why it makes us stand
out and when it counts as done.

Status: ✅ done · 🟡 in progress · ⬜ not started

---

## A. "What's signed is what runs" (governance)

### 1. Spec tied to the running config ✅
**Why it stands out:** competitors keep specifications in Word documents and email; we tie the
signed-off spec to the exact config by its fingerprint.
- [x] Spec generated from config, sign-off by chosen reviewers, PDF and Word export
- [x] Optional rule: config can't go live without a signed-off spec for exactly that config
- [x] Show the signed spec version on each live integration ("Running: v3, signed 10 Dec by Priya, Ben")
- [x] Warning badge when the running config has no matching signed spec
- [x] One-click **audit pack** per integration: spec PDF, approvals, version history, sign-offs (ZIP)

**Done when:** an auditor can open any live integration and see, in one place, who specified,
signed, approved and deployed exactly what is running.

### 2. Four-eyes on message repair ✅
**Why it stands out:** editing and resending a failed payment is the riskiest daily operation in a bank.
- [x] Setting: "Edited messages need approval before resend" (per integration, or for all integrations)
- [x] Repair request with before/after diff, approved by a second person
- [x] Original, edit and approval kept in the message timeline

**Done when:** an operator's edited payment cannot leave Parley without a second person's approval.

### 3. Compliance basics ✅ (SAML left for later)
- [x] Tamper-evident audit log (hash-chained) of every security and config event, with search, chain verification and CSV/JSONL export
- [x] Data retention per integration or as a default (delete payloads after N days and keep metadata; delete whole messages after M days)
- [x] Single sign-on with OpenID Connect (Microsoft Entra ID / AD FS, Okta, Keycloak, Ping), roles mapped from directory groups on every sign-in
- [ ] SAML 2.0 single sign-on (left for later: the identity providers banks use support OpenID Connect)

---

## B. Start from what teams already have (speed)

### 4. Smarter mapping ✅
**Why it stands out:** today's matching is by name; bank fields often have unrelated names.
- [x] Smart suggestions for fields whose names don't match, with a reason shown ("Ustrd = remittance", "Dbtr.Nm = debtor name"): built-in ISO 20022 and banking glossary, meaning-based scoring, debtor/creditor and credit/debit conflict protection; runs fully offline (no external AI service)
- [x] Learn from approved mappings: suggestions improve with every integration
- [x] Explain every rule in plain words in the spec, including why a field was suggested
- [ ] Optional: plug in a bank-approved AI model (on-premise) for the remaining hard cases (now item 17)

### 5. More starting points ✅
- [x] Import XSD and JSON Schema as source/target definitions (no sample needed): mandatory flags, lengths, patterns, code lists, choices, repeating elements; XML output carries the schema namespace
- [x] Multi-sheet mapping workbooks (one sheet per message type), several rules per cell
- [x] Export a config back to a mapping spreadsheet (Excel/CSV, request and response sheets) that can be imported again

**Done when:** a typical bank mapping workbook becomes a tested, spec'd integration in under an hour.

---

## C. Built for operations teams

### 6. Operations console ✅
- [x] Failed-message queue with bulk resend (respecting four-eyes)
- [x] Alerts by email / Microsoft Teams / Slack on failure spikes or stuck queues
- [x] Dashboards: volume, success rate, latency per integration and per partner
- [x] Dead-letter queue and scheduled automatic retries

### 7. Validation and safety ✅
- [x] Validate input and output against XSD / JSON Schema per integration
- [x] Business rules (e.g. amount > 0, currency in list, IBAN/account format checks)
- [x] Duplicate detection by reference within a time window

---

## D. Regional focus (India and Southeast Asia)

### 8. Ready-made mappings ("accelerators") ✅ (regional scheme flows need the bank's guidelines)
**Why it stands out:** large vendors are generalists; specialists focus on SWIFT and the big markets.
These are **our own** mapping templates and specs, not standards content: they work on top of the
format definitions the customer uploads to the directory (item 9).
- [x] Common bank flows: legacy/proprietary → ISO 20022 payment initiation (JSON and CSV → pain.001), status (pain.002 → JSON) and statement (camt.053 → JSON ledger)
- [x] SWIFT MT ↔ MX style conversions: MT103 → pacs.008, pacs.008 → MT103, MT940 → camt.053 (generic MT tag:value codec; field use confirmed against the customer's own definitions)
- [ ] Regional flows for Singapore (FAST, MEPS+) and India (NEFT / RTGS, UPI-related): the schemes give their usage guidelines to member banks only. Path today: pain.001 / pacs.008 accelerator + the bank's uploaded guideline + Compare. Package them as accelerators with a pilot bank.
- [x] Each accelerator: our mapping, fictional sample files and a pre-written spec; checked against the customer's directory entry (paths, mandatory fields, sample output validated against their XSD) before a draft integration and spec are created
- [ ] Later: camt.053 → MT940, pain.002 / pacs.002 ↔ MT199-style status, structured addresses and UETR in MT ↔ MX

---

## D2. Format directory

### 9. Format directory with gap analysis, customer-owned and fully offline ✅
**Why it stands out:** banks and enterprises juggle many standards (ISO 20022, CBPR+, MEPS+, FAST,
SWIFT MT, NEFT/RTGS, NACHA, EDI, HL7…). Parley gives them one local library of the formats **they
already hold**, shows how their own format differs from each one, and writes the spec for the gap.
Nothing leaves their environment.

**Principle: the customer owns the directory.** Parley ships an **empty** directory plus the tools
to fill it. The bank (or any company, in any industry) uploads and maintains the format
definitions it has licences or memberships for. Parley uses them as they are. We never bundle,
download or update standards content ourselves. This keeps Parley industry-neutral, avoids
licensing issues, and stops us becoming the bottleneck for every standard in every industry.

- [x] **Format directory**: a browsable, searchable library inside Parley. Each entry records the
      standard, message type and version, and every field with its path, data type, length, whether it's
      mandatory, allowed codes and description
- [x] **Upload formats**: import the customer's own definitions: XSD files, JSON Schema, usage-guideline
      exports (e.g. CBPR+ or MEPS+ specs), MT field specs, or a spreadsheet in a simple template
      (usage-guideline and MT field specs go in through the spreadsheet template; ISO type names like
      Max35Text and multiplicities like [0..n] are understood)
- [x] **Maintain**: edit, version and retire entries; who uploaded what and when; older versions stay
      available for integrations that still use them
- [x] **Control**: managing the directory needs its own permission (e.g. `formats.manage`), and changes go
      through maker–checker like integrations
- [x] **Compare**: the user uploads their existing format (sample file, XSD or mapping sheet) and picks a
      directory format. Parley shows a side-by-side gap report:
      - fields that match (with the suggested mapping)
      - mandatory fields of the chosen format that their format is missing
      - fields they send that the chosen format has no place for
      - type, length and code-list conflicts (e.g. name longer than 140 characters, currency not ISO 4217)
- [x] **Generate a spec** from the comparison: gap analysis, proposed mapping, open points; it goes through
      the existing sign-off flow and exports to PDF/Word
- [x] **One click to an integration**: turn the proposed mapping into a config (then normal maker–checker)
- [x] **Offline by design**: no internet calls anywhere in this feature; works in air-gapped installs
- [x] **Directory export/import** between the customer's own environments (e.g. test → production)
- [x] For demos only: a few small **fictional** formats we write ourselves, clearly marked as samples

**Done when:** a bank uploads its own CBPR+ pacs.008 definition, an analyst compares their legacy
payment file against it, and gets a signed-off gap-analysis spec and a draft integration, with the
machine never connecting to the internet.

---

## E. Run anywhere, simple price

### 10. Deployment options ✅
Decided 12 Dec 2026: everything lives in `deployment/`; Oracle 19c and later; Kubernetes with OpenShift, plain
servers (systemd) and single-server Docker Compose; Alembic for database upgrades; SQL Server later (item 46).
- [x] 10.1 Database upgrades (`deployment/database`): numbered Alembic upgrade scripts with a 1.1.0 baseline;
      databases set up earlier are recognised and marked, nothing recreated; `UT_DB_AUTO_UPGRADE` (on: upgrade at
      start-up; off: refuse to start until upgraded); ready-to-run SQL for PostgreSQL and Oracle generated for
      DBAs; `python -m app.dbmigrate status | upgrade | sql | history`; a newer database than the release is
      refused; the baseline can't be downgraded (restore the backup); database version in Admin › About.
      Portable column types (JSON as CLOB, UTC timestamps, identity columns, SMALLINT true/false on Oracle 19c).
      Tested on PostgreSQL 16 (both routes and the full test suite) and SQLite
- [x] 10.2 Oracle Database 19c+ support: python-oracledb in thin mode (`oracle://…?service_name=`), Oracle locking
      through `app_locks` rows (upgrade 0002) instead of PostgreSQL advisory locks, portable day function, Oracle
      SQL files with explicit COMMIT; least privilege on both databases (`setup/` create-user scripts, generated
      `grants_app_user.sql`, `UT_DB_SCHEMA`); live checks for any real database (`tests/test_live_databases.py`).
      Proven on PostgreSQL 16 (live checks, least-privilege route, full suite); ready to run on a live Oracle,
      not yet run there
- [x] 10.3 Container image and single-server Docker Compose (`deployment/docker`, `deployment/config`): one image for
      web, worker and database upgrade (non-root uid 10001 / group 0 for OpenShift, read-only root filesystem,
      health check, OCI labels); commands web, worker, db-upgrade, db-status, db-sql; Compose for one server
      (upgrade step before web, read-only, no capabilities, optional bundled PostgreSQL and queue worker);
      `parley.env.example` with every setting; `.dockerignore`. Fixed: several web processes starting together on
      a new database crashed (start-up steps now run under a lock). Image built and smoke-tested by GitHub Actions
- [x] 10.4 Helm chart for Kubernetes and OpenShift (`deployment/kubernetes`): web and worker, database upgrade Job
      before install and upgrade, Ingress or OpenShift Route, storage kept on uninstall, NetworkPolicy, disruption
      budget; non-root, read-only, seccomp; secrets only from a Secret you create (the schema refuses keys in
      settings); refuses several pods on ReadWriteOnce storage; examples for production, high availability and
      OpenShift. Checked by GitHub Actions: helm lint, every example rendered and validated against Kubernetes 1.29
- [x] 10.5 Plain servers without Kubernetes (`deployment/vm`): install.sh (RHEL 8-9, Ubuntu 22.04-24.04; releases side
      by side under /opt/parley, settings in /etc/parley, data in /var/lib/parley, system user parley; offline with
      --wheels), rollback.sh, uninstall.sh, hardened systemd services (exposure 1.5). Tested: install, upgrade,
      rollback and removal on Linux with PostgreSQL 16; unit files verified. Fixed on the way: settings with & or
      spaces need quotes; Parley refuses SQLite when PARLEY_ENV is production
- [x] 10.6 Air-gapped install (`deployment/offline`): build-bundle.sh makes one archive with the source and deployment
      files, wheels for Python 3.11-3.13, the image and the packaged chart, a licence list, a manifest and SHA-256
      checksums (optional GPG signature); verify-bundle.sh refuses changed, missing or added files. Parley makes no
      outbound call of its own (a test keeps hard-coded addresses out). Tested: bundle built and verified, tampering
      caught, plain-server install from the bundle with no package index; CI builds the full bundle and runs the
      loaded image with no network
- [x] 10.7 Guides (`deployment/docs`): installation (preparation, checks, go-live), upgrade and rollback, backup and
      restore (database, keys, data volume, settings), sizing (starting points, database growth; no benchmark
      yet, item 11), hardening checklist, and a data-residency note (what is stored where, what leaves the network
      and when, retention) for risk and compliance teams

### 47. Client certificates (mutual TLS) ✅ (found while writing the data-residency note, 12 Dec 2026)
- [x] Outbound calls with a client certificate from a secret (18 Dec 2026): `tls:` on outbound `http`, `http_poll` and
      `lookup_api` (`client_cert_env`, `client_key_env`, optional `key_password_env`, `ca_env` for a partner's private
      CA); each a secret holding PEM text or the path of a mounted file; certificate checking can't be switched off;
      clear errors (a cert and key that aren't a pair, a missing secret) that aren't retried; Test connection shows
      the certificate's subject and expiry (warning within 30 days). Tested against a real HTTPS server that
      requires a client certificate, with a private CA and an encrypted key
- [x] Inbound client certificates: checked at the bank's ingress or proxy in front of Parley (documented)
- [ ] Later: client certificates for OAuth2 token requests (`token_url`) and for Kafka / RabbitMQ (today their own
      TLS settings)

### 49. Table review ✅ (22 Dec 2026, asked for after many items each added a table)
- [x] Every table reviewed (`deployment/database/docs/TABLE_REVIEW.md`): 41 → 38. awaited_replies merged into
      messages, flow_waits into queue_items, poller_state and queue_rates into integration_state; unused
      large_files.errors_ref dropped; index on messages (integration_id, created_at); flow_keys indexed as queried;
      on Oracle queue_items, merge_items and flow_keys get a generated id (rows could not be added there before).
      Upgrade 0010 copies the data across and back. Retention now leaves messages in progress alone and clears
      PDF fields, fuzzy-duplicate text and dead messages' retry copies with the other payloads

### 46. Microsoft SQL Server support ✅ (agreed 12 Dec 2026: after Oracle; built 23 Dec 2026)
- [x] SQL Server 2019+ (and Azure SQL) as Parley's database: pymssql driver (no ODBC driver or client to install;
      `sqlserver://user:pw@host:1433/parley?encryption=require`; `mssql+pyodbc` works too); times as DATETIME2(6) in
      UTC, text as VARCHAR(max), JSON as NVARCHAR(max), true/false as BIT; named locks with `sp_getapplock`; the
      queue takes work with UPDLOCK, READPAST; a filtered unique index for one open merge window per integration.
      The database must use a UTF-8, case-sensitive collation (e.g. Latin1_General_100_CS_AS_SC_UTF8): Parley
      refuses another one and says what to do. DBA files: `sql/sqlserver/` (install, grants) and
      `setup/sqlserver_create_users.sql`. Found on the way: pymssql sends values as SQL literals and SQL Server
      drops a backslash at a line end together with the line break, which corrupted a stored XSD; such pairs are now
      doubled so text is stored exactly. Proven on every change in GitHub Actions against SQL Server 2022: 467
      developer tests, the upgrade scripts with data, the DBA's install SQL, the collation check and the 140-test
      API suite

### 48. Large-enterprise scale 🟡 (agreed 12 Dec 2026: Parley is for organisations of any size, in any industry)
**Why it matters:** a global bank or retailer runs thousands of integrations and partners and millions of messages
a day, across data centres, with its own monitoring, identity and vendor due diligence. Parley already scales out
(several web instances, PostgreSQL, Oracle or SQL Server, Kubernetes), but these gaps stand between it and the largest estates.
Items already on the roadmap that large customers need: very large files (20), multi-tenancy for business units
(13), SAML (3), Git and promotion (26, 27), IBM MQ (12), SQL Server (46), mutual TLS (47), SFTP (15).
- [ ] **Proven scale:** load and soak tests at enterprise volumes (e.g. 10 million messages a day, 5,000
      integrations, 10,000 partners), published throughput and 95th-percentile latency per instance (with item 11's benchmark)
- [x] **Stateless instances (48.1, 14 Dec 2026):** running configurations and their XSLT files are kept in the
      database (`config_files`, upgrade 0003); each instance keeps a private copy and checks a change counter every
      `UT_CONFIG_REFRESH_SECONDS` (default 2), fetching only what changed. Any number of instances run without shared
      ReadWriteMany storage (proven with two servers on PostgreSQL, each with an empty folder). The integrations folder
      becomes a seed folder (new files imported once, deleted files not brought back); `UT_CONFIG_STORE=files` keeps
      the old behaviour. XSLT files: upload, list (with the integrations that use them) and delete in
      `/api/v1/config-store`, administrators only and audited. Helm no longer needs a volume for configurations.
      *To do later:* XSLT changes through maker-checker like configurations; a screen for them in Admin
- [x] **Absorb peaks (18 Dec 2026):** `queue: {enabled: true}` per integration (off by default: callers still get the
      transformed reply): the caller gets 202 with the message id at once; the message waits in the database
      (`queue_items`, upgrade 0005, payload encrypted with the data key and deleted once processed) and every
      instance's workers (`UT_QUEUE_WORKERS`, default 4 per process) process it. Back-pressure: 429 with Retry-After
      above `UT_QUEUE_MAX_DEPTH` (100,000) or the integration's `max_depth`. Priority lanes (`priority` 1–9), a rate
      limit per integration shared by all instances (`rate_per_second`), ordering per key (`order_by`, by the queue's
      own sequence, not server clocks). Workers skip rows another holds (FOR UPDATE SKIP LOCKED on PostgreSQL and
      Oracle); a stopped instance's claims are taken over after `UT_QUEUE_LEASE_SECONDS`, and a message already
      finished is not processed again; at-least-once delivery. `GET /api/v1/queue`; Prometheus
      `parley_queue_messages`, `parley_queue_oldest_seconds`. Checked with three servers (2 processes each) on
      PostgreSQL: a 3,000-message burst all accepted, each delivered exactly once, 0 of 2,610 same-account pairs out
      of order, payments before reports. Fixed on the way: processes starting together without UT_SECRET_KEY could
      each create a different fallback key (now created once at start-up, never overwritten)
- [x] **Background jobs once, not per process (48.2, 18 Dec 2026):** the web processes of every instance compete
      for a lease in the database (`scheduler_lease`, upgrade 0004); only the holder runs retention, retries, alerts,
      SLA checks, pollers and the nightly checks. It renews the lease in its own thread, so a long job doesn't lose
      it; a crashed holder is replaced when the lease expires (`UT_JOBS_LEASE_SECONDS`, default 30), a stopped one
      at once. When each job last ran is kept in `job_state`, so the new holder carries on the schedule (an hourly
      job isn't rerun). `GET /api/v1/jobs` (administrators): the holder and each job's last run, time, result and
      process. Proven with three servers on PostgreSQL: one ran every job; after a hard kill another took over in
      5 s (lease 6 s), after a normal stop in about 1 s
- [ ] **Database at scale:** messages and events partitioned by date, archiving of old messages to cheaper storage,
      read replicas for dashboards and reports, connection pooling guidance (PgBouncer, Oracle DRCP)
- [ ] **Disaster recovery and high availability:** active-passive across data centres or regions with documented
      recovery point and time objectives, a DR drill guide, zero-downtime upgrades
- [ ] **Observability:** Prometheus metrics, OpenTelemetry traces across receive, transform and deliver, JSON logs,
      the audit log streamed to the bank's SIEM (syslog, Splunk)
  - [x] Prometheus metrics (18 Dec 2026): `/metrics` with `UT_METRICS=on` (off by default) and optional bearer
        `UT_METRICS_TOKEN`; messages by integration and outcome, time per message and per stage, API requests by
        route template; database figures the same on every instance (open failed / retry / dead / review messages,
        pending repairs, background-jobs lease held, last success and failures per job, database up). Added up across
        web processes (proven with 2 processes: 10 of 10 counted)
  - [x] JSON logs (`UT_LOG_FORMAT=json`): message id, integration and trace id on each line; uvicorn's lines too
  - [x] OpenTelemetry traces (`OTEL_EXPORTER_OTLP_ENDPOINT`): `parley.message` with `parley.transform` and
        `parley.deliver`, continuing the caller's W3C `traceparent` and passing it on to the target; proven against
        an OTLP receiver
  - [ ] The audit log streamed to the bank's SIEM (syslog, Splunk HEC)
- [ ] **Enterprise identity and access:** user provisioning from the directory (SCIM), permissions per business
      unit or integration group, delegated administration
- [ ] **B2B protocols large partners require:** AS2 for EDI (retail, manufacturing), alongside SFTP (15) and IBM MQ (12)
- [ ] **Vendor due diligence:** a software bill of materials, signed images, vulnerability scanning in CI, an
      independent penetration test, a security whitepaper, long-term-support releases with a published support policy
  - [x] Software bill of materials (18 Dec 2026): `SBOM.cdx.json` (CycloneDX 1.5, validated) in every offline bundle,
        built offline from the wheels shipped (`deployment/offline/sbom.py`); the image's SBOM from CI
  - [x] Vulnerability scanning in CI (`.github/workflows/security.yml`): pip-audit on the Python packages and Trivy
        on the image, on every change and every Monday. Agreed 23 Dec 2026: the check fails for every known
        vulnerability; a fix is applied as soon as one exists, and one without a fix is listed below until it can be
        applied
  - [ ] **Open vulnerabilities waiting for a fix** (remove each line once upgraded and the check is green):
    - [ ] Pillow 13.0.0, CVE-2026-137940 (found 22 Dec 2026, no fixed release yet): integer divide and modulo in
          `ImageMath`. Pillow comes in through the PDF and OCR packages; Parley's code never calls `ImageMath`.
          Action: upgrade Pillow in `requirements.txt` and the image as soon as a fixed release is published
  - [ ] Signed images: needs a decision on where images are published (e.g. GitHub Container Registry), then
        keyless signing with cosign and the signature check in the install guides
  - [ ] Penetration test, security whitepaper, support policy and a security contact (needs the company's details)

**Done when:** a load test at 10 million messages a day passes with published figures, instances run without
shared storage, and a bank's vendor-risk questionnaire can be answered from published documents.

### 11. Packaging and licensing 🟡 (planned 26 Dec 2026; licence file built 26 Dec 2026)
Agreed 26 Dec 2026: the repository becomes private with a proprietary LICENSE; **Parley does not run without a valid
licence file**; editions Starter, Business, Enterprise; limits on environments and instances only; prices later.
- [x] 11.1 Licence file (26 Dec 2026): JSON signed with Ed25519 (customer, edition, environments, instances per
      environment, add-ons, start, end, grace days, support end), checked offline against public keys in
      `app/licence_keys.py`. No valid licence (missing, changed, unknown key, not started, ended): Parley refuses to
      start. Checked every minute while running: when it ends, messages are refused (503), background jobs and queue
      workers pause, screens show a stop page where an administrator uploads the renewal; nothing stored is lost.
      Warnings 30 days before the end. Found in `UT_LICENCE` (also from the secrets manager), `UT_LICENCE_FILE`,
      `/etc/parley/parley-licence.json`, `./licence/`, or uploaded in Admin › Licence (audited). Admin › Licence: the
      licence, servers running Parley now (table `instances`, upgrade 0021; over the limit warns), other files and
      why they aren't used. Owner's tools: `tools/licence/keygen.py` (private key outside Git, passphrase) and
      `issue.py` (issue, verify). Development key for tests, CI and the demo, refused where `PARLEY_ENV=production`,
      kept out of the image and bundle. Helm mounts the Secret `parley-licence`; Compose mounts
      `deployment/config/parley-licence.json`. Owner's guide `docs/LICENSING.md`; proprietary `LICENSE`. Checks: 12
      dev tests, the api suite (a changed licence refused), the ui suite (screen, stop page, renewal)
- [ ] 11.2 Editions switch features on and off (Business: regression testing, replay, reconciliation, drift and API
      watch, Envoy, Jira / ServiceNow / Teams, Git, MCP; Enterprise: evidence pack, promotion, business units);
      security never locked to an edition; features outside the edition shown as "In Business edition"
- [ ] 11.3 Usage report: a file the customer downloads and sends each quarter (servers, integrations, messages per
      month for information); nothing sent automatically
- [ ] 11.4 **Pending until the first customer** (decided 26 Dec 2026: the repository stays public for now):
  - [ ] Make the repository private (GitHub › Settings › General › Change visibility); check Render can still read
        it and that the GitHub Actions minutes for private repositories are enough
  - [ ] Replace the development signing key (its private half has been public): new key in `tests/licence/`, the
        new public key in `app/licence_keys.py`, reissue `licence/parley-licence.json`
  - [ ] Create the production signing key (`python tools/licence/keygen.py --key-id parley-1` on the owner's
        computer) and commit the public key; issue the customer's licence with `tools/licence/issue.py`
  - [ ] Have a lawyer review `LICENSE` and put the registered company's name in it
- [ ] Cost a customer can forecast (complaint scan, 23 Dec 2026: per-task and per-operation metering is the most
      common iPaaS complaint): no per-message, per-connector or per-operation charges; a price calculator on the
      website from environments and instances only (needs the prices)
- [ ] Published benchmark: messages per second per instance (Python now, Java later; with item 48's load test)
- [ ] Package matching, golden records, survivorship and cross-reference (item 22) as a light MDM offer ("Parley Reference Hub") for customers who want 20% of an MDM suite

---

## F. Platform

### 12. Move to Spring Boot ⬜ (agreed: after the product is complete in Python)
- [ ] Java 21 + Spring Boot 3, same YAML configs, REST API, UI and database tables
- [ ] Pass the existing API tests against the Java version
- [ ] IBM MQ connector (JMS), Saxon for XSLT

### 13. Multi-tenancy ⬜
- [ ] Separate customers or business units: users, integrations and messages per tenant

---

## G. Go to market

### 14. Brand and pitch 🟡
- [x] Name: **Parley**, tagline "Where every system meets."
- [x] Category: **Enterprise Data Interoperability Platform**; positioning line and vision agreed (see `docs/BRAND.md`)
- [x] Use the category line on the login page, README and spec documents (generated documents carry it in their footer)
- [x] Logo and favicon: "the meeting point" (decided 11 Dec 2026), applied to the app, login page, favicon and every generated PDF, Word and HTML document (`app/brand/`, `docs/BRAND.md`)
- [ ] One-page website and a 2-minute demo video (website draft 12 Dec 2026: `website/` on branch `website/parley-one-page`, internal, never shipped to clients; before publishing: contact e-mail, founder bio and photo, domain)
- [ ] Pitch deck for banks, NBFCs, payment companies and enterprises in other industries, from a first pilot to a large estate
- [ ] Check trademark and domain availability for "Parley" in Singapore and India
- [ ] First pilot customer

---

## H. Make every claim in our vision true

Our vision (`docs/BRAND.md`) promises "any application, API, file, message, database or partner",
AI-assisted mapping, enrichment and orchestration. These items close the gap between what we say
and what Parley does today. Until each one is done, sales material describes it as "on the roadmap".
The use-case library (`test-automation/reports/COVERAGE.md`) shows which of the 132 use cases each item unlocks.

### 15. Database and ERP connectors 🟡
**Why it matters:** many integrations start or end in a database table or an ERP, not an API or a file.
- [x] Database source and target (any SQLAlchemy database with its driver: PostgreSQL, Oracle, SQL Server, MySQL, SQLite): read by query with a watermark and an optional after-success update; write by insert or upsert in one transaction; connection URL only from an environment variable
- [x] Change capture by watermark column or status flag, so the same row isn't sent twice; one instance polls at a time (lease)
- [x] File exchange folders for ERPs and partners that only exchange files (IDocs, flat files): pick up with archive/failed folders, write atomically; restricted to UT_FILE_ROOTS
- [x] Pulling from partner / SaaS / ERP APIs page by page (`http_poll`: items, next link incl. OData, changed-since, same-host links only); sending over HTTPS with OAuth2/JWT and keeping the reply
- [x] E-mail inbox connector: collect attachments (orders, invoices, supplier files) over IMAP/TLS, approved senders only
- [x] SFTP client (18 Dec 2026): `type: sftp` inbound (polled; pattern, minimum age, archive to processed / failed)
      and outbound (hidden `.part` upload renamed when complete, never overwrites, optional `.sha256` file);
      password or private key (Ed25519, ECDSA, RSA; encrypted keys) from the secret store; the server's key must
      match `host_key` (no trust on first use); Test connection; dependency map. Tested against a real SFTP server
- [ ] Native SAP RFC/IDoc and stored-procedure calls
- [ ] Industrial and IoT streams: MQTT, OPC UA, Modbus
- [ ] Legacy estates (complaint scan, 23 Dec 2026: "the long tail still lives there"): IBM i (AS/400) Db2 and
      Db2 for z/OS tables, and IMS / VSAM data through the bank's existing extract or MQ route, each with Test
      connection (COBOL copybook files work today, item 19)
- [x] Each connector: part of the integration config, so every change is audited and goes through maker-checker; poller status and "run now" (`/api/v1/pollers`)
- [x] Test connection (integration › Test connection, `POST /api/v1/integrations/{id}/test-connection`): secrets found, address answers (HEAD, nothing sent; OAuth2 token fetched for real), database connects and the outbound table exists, folder readable/writable, IMAP sign-in, Kafka topic and RabbitMQ queue exist (passive), and every live lookup in the mapping; audited

**Done when:** a bank can move rows from an Oracle table into pain.001 files, and post the results back, without code.

### 16. Enrichment ✅
**Why it matters:** messages often need data the sender doesn't have (a BIC from an account, a customer's risk rating, an FX rate).
- [x] Reference tables inside Parley (upload CSV/Excel, versioned, maker-checker, audited), used in mappings: `lookup_table: branch-bics` and `ref()` in calculations
- [x] Dated tables (`valid_from` / `valid_to`): the FX rate or tax rate valid on the transaction date
- [x] Live lookups during a transformation: `lookup_api` (GET/POST, bearer or API key from a secret, `result` path, timeout, cache) and `lookup_db` (one read-only SELECT with `:key`, first column of the first row); `on_missing` / `on_error`: reject, default, keep or skip; explained in the spec and the field lineage
- [x] Clear behaviour when a lookup fails: reject (message goes to repair), use a default, keep, or leave out
- [x] Lookups and calculations explained in plain words in the specification
- [x] Enrichment steps shown in the message timeline: one "enriched" line per source (reference table with version, API, database): calls, from cache, found, missing, failed, time; also when the message fails

### 17. AI-assisted mapping 🟡
**Why it matters:** "AI-assisted" must mean a real model helps; today's smart matching is a rule-based glossary that learns from approved mappings.
- [ ] Pluggable AI model for mapping suggestions: the bank's own on-premise model, or a cloud model the bank approves; switched off by default
- [ ] Only field names, types and descriptions are sent to the model, never message payloads; every call is logged
- [ ] AI suggestions are labelled as such, with a confidence and a reason, and always need a person to accept them
- [ ] AI drafts of specification text (purpose, assumptions) and of business rules from a usage guideline, again for a person to approve
- [x] AI field extraction from documents (`source.options.ai` on `format: pdf`): any OpenAI-compatible endpoint named by an environment variable (the bank's own model server or an approved cloud service), off unless configured; only the document text and the field descriptions are sent; fields the rules already found are not asked for; every AI value is labelled `source: ai` with a confidence and goes to a person (document review) before the message continues
- [ ] Measure it: share of suggestions accepted, compared with the built-in matcher

### 18. Orchestration 🟡
**Why it matters:** real flows are rarely one message in, one message out.
- [ ] Multi-step flows: receive → validate → enrich → transform → deliver to one or more targets, with a step per stage
- [x] Routing by content and one-to-many delivery (`routing.routes` with `when:` conditions, mode all/first, no-route rejected or ignored); splitting a batch into one message per item (`routing.split`); routed messages linked to their parent and repairable on their own; loops stopped after 5 levels
- [x] Filtering items (`mapping.filter` with `keep_if:`), e.g. only opted-in customers
- [x] Merging many messages into one output (19 Dec 2026): `merge:` per integration (off by default); each message is
      checked and mapped as it arrives, answered 202 and kept in the open merge window; the window closes every 60
      minutes, at set times, when full (10,000 messages or 50 MB), when idle, or by a person, and one list or one
      summary row per group (count, sum, avg, min, max, from, last; rounded half up) is built and delivered like any
      message (merge_windows, merge_items, upgrade 0007). One open window per integration; a message arriving
      while its window closes goes to the next; a window is never built twice (correlation id `merge-<window>`);
      settings pinned per window, a change closes it first; waiting records encrypted and cleared once built;
      resending the output delivers it again, not merged twice. Operations › Merge windows. `hours_between`,
      `days_between` and `[-1]` (last item) for transit and lead times. LOG-20 now ready. Checked with two servers
      on PostgreSQL, 1,000 messages at once: 20 windows of exactly 50, each record in exactly one output
- [x] Steps in dependency order across several inputs (22 Dec 2026): `depends_on` per integration (the step that
      goes first, `key` in this message, `matches` in the other step's messages, `within_minutes`, `on_timeout`
      fail | release). A message whose records aren't all delivered yet waits (status `waiting`, payload encrypted
      with the data key) and shows what it waits for and which failed message blocks it; a background job, once
      across instances, releases it in arrival order as soon as nothing is missing, so chains (deals → contacts →
      accounts) run step by step; at the deadline it fails with the missing keys (a resend waits again) or is
      released anyway. Delivered records stay delivered after retention deletes their message. Refused with very
      large files, or towards a step that merges. `GET /api/v1/flows/waiting`; Messages › status "waiting for a
      dependency" (flow_keys, flow_waits, upgrade 0009). SAS-10 now ready: opportunities, contacts and accounts
      arrive in the wrong order and complete in the right one
- [x] Scheduled flows and waiting for a reply (20 Dec 2026): polled sources run at set times (`inbound.schedule`: times,
      days, time zone; a time missed while no instance ran is made up within `catch_up_minutes`, else recorded as
      missed). `expect_reply` on the sending integration and `reply_for` on the receiving one link a reply to its
      original by the key it quotes (e.g. pain.002 OrgnlMsgId ↔ pain.001 MsgId): accepted, rejected, pending
      (interim status), received, overdue after `within_minutes` (a late reply still links), unmatched replies kept
      or refused; a resend takes over the wait; alert rules `reply_overdue` and `reply_rejected`; Messages filter by
      reply status (awaited_replies, upgrade 0008). BNK-21 (payment files out, status reports back) is a new ready
      use case. Found on the way: a misspelt key in a mapping rule (e.g. `tranform:`) was ignored without a word;
      it is now refused when proposed
- [x] Visual flow view (22 Dec 2026): integration › Flow draws each integration's flow from its running
      configuration: receive (source, schedule, format), queue, wait for the steps before (depends_on), document
      review, input checks, link to the original (reply_for), mapping (fields, tables, live lookups,
      calculations, filter, XSLT), output checks, merge, routing (each route with its condition), delivery and
      retries, the reply mapping and the reply expected; with the integrations before it (routers, the steps it
      waits for, the sender of the originals) and after it (route targets, steps that wait for it, where its
      replies come), each one click away. Each message shows the same steps with what happened at each: done,
      failed (with the error), waiting (with what it waits for), skipped or not reached.
      `GET /api/v1/integrations/{id}/flow`; `flow_steps` on `GET /api/v1/messages/{id}`. Nothing is stored
- [x] Compensation when a later step fails (23 Dec 2026): `compensate: {integration, when}` per integration. When
      another route of the same message gives up for good (failed, or dead after its retries, also when that
      happens later), each delivered route with `compensate:` is undone: its delivered output goes through the
      named integration (e.g. a cancellation) as a new message (channel `compensation`, linked to the message it
      undoes) with that integration's own mapping, approval, delivery, retries and repair. Each message is undone
      at most once; if its output is no longer stored, it says so on the message. `when: manual`: only when an
      operator asks (message › Undo…, `POST /api/v1/messages/{id}/compensate` with a reason, audited). The flow
      view shows the undo step and the undo integration. RET-21 (order to ERP and warehouse, cancelled in the ERP
      when the warehouse refuses it) is a new ready use case. No new table or column

### 19. More formats and calculations ✅
**Why it matters:** found by the use-case library (`test-automation/use-cases/`): these gaps block or limit 30 of the 130 use cases.
- [x] YAML as a source and target format; input character encodings honoured (UTF-8, UTF-16 with BOM, Windows-1252, ISO-8859-x) with a clear error on undecodable files
- [x] EDI codecs: ANSI X12 (850, 856, 810…), UN/EDIFACT (ORDERS, DESADV, INVOIC, DELFOR…) and TRADACOMS (UK retail), syntax only, read and write; loops from options; envelopes and control counts written automatically; message definitions come from the customer's format directory
- [x] HL7 v2 codec (read and write: components, repetitions, subcomponents, escape sequences, OBR/OBX loops), so ADT/ORU messages map to and from FHIR
- [x] Native Excel (.xlsx) files as message input, not only as mapping sheets (stored and resent as base64)
- [x] Calculations (`calc:`): exact decimal arithmetic, rounding rules (half-up, half-even, cash rounding, ceil, floor), sum/count/avg/min/max and sum_if/count_if over groups, conditions; used for tax, FX conversion, totals, minor units → major units, OEE
- [x] EBCDIC and COBOL copybooks for mainframe files, read and write (`format: cobol`): COMP-3, binary, zoned/overpunched signs, OCCURS (DEPENDING ON), REDEFINES, line-sequential ASCII
- [x] Output shapes: element names taken from data (`name_from`, e.g. XBRL facts), XML namespace prefixes (`target.options.namespaces`), a JSON list as the root (`unwrap`, e.g. JSON Patch)
- [x] PDF and scanned documents as input (`format: pdf`): text PDFs read exactly, scanned pages through OCR (Tesseract, in the Docker image); field rules (after a label, same or next line; regex; types text/number/amount/integer/date; required; default; page) and table rules (row pattern with named columns, start/stop/skip); table lines that don't match are reported, not dropped; optional AI extraction (item 17)
- [x] Document review (`document_review.when: always | uncertain | never`): documents with a missing field, an unread table line, OCR pages or AI values wait in Admin › Approvals › Documents; the reviewer sees the original PDF beside the fields, corrects fields and lines, and approves (processing continues as a linked message, corrections recorded as `source: person`) or rejects with a reason; all audited; the original PDF is kept and can be opened from the message
- [x] Word (.docx) and image files (PNG, JPEG, TIFF) as input (23 Dec 2026): `format: docx` reads paragraphs, tables,
      headers and footers exactly (a table row is one line with its cells joined by " | ", and the cells are also in the
      tree as `grids`); `format: image` reads PNG, JPEG and every page of a TIFF by OCR, always shown to a person
      in document review; the same field, table and AI rules, review queue and original-file view as PDF (the review
      screen shows a Word document's text and a TIFF as PNG); use cases AI-11 and AI-12
- [x] Output in other character encodings (18 Dec 2026): `target.options.encoding` for csv, txt, x12, edifact, tradacoms,
      hl7 and xml (whose declaration and bytes now agree, which they didn't before); bytes on the wire for HTTP, folder,
      Kafka, RabbitMQ and the reply to the caller, `charset=` in the content type; text stored and shown as usual; a
      character the encoding lacks stops the message with the character and line, or `encoding_errors: replace` writes `?`

**Done when:** the use cases tagged "Roadmap 19" in `test-automation/reports/COVERAGE.md` are moved to ready and pass.

### 20. Large files and high volume 🟡
**Why it matters:** retailers, logistics firms and banks move 5–100 GB files; a normal message is loaded into memory whole.
- [x] Stream record by record for CSV, fixed-width, JSON lines and repeating XML, so memory stays flat whatever the file size
      (`large_file:` per integration; every default — 10,000 records a chunk, skip and report bad records, stop above
      0.1%, deliver when complete, refuse duplicates — can be changed per integration)
- [x] Chunking with restart: a stopped or failed file resumes from the last good chunk, not from the start; an API
      target that stops part way leaves the file `partly delivered`, and Resume carries on from the first chunk not delivered
- [x] Large payloads kept in object storage (S3-compatible or a shared disk), encrypted, with only a reference in the database
- [x] Bad records set aside in an error report; record counts and control totals reconciled before anything is delivered
- [x] SFTP and folder pickup of files of any size once their size stops changing (optional `.done` marker and
      required `.sha256`); delivery as a `.part` file renamed when complete
- [x] Operations › Large files: progress, time left, counts, control totals, latest chunks, Resume, Cancel, error report, download
- [ ] Performance suite proves 5, 20 and 100 GB files with published throughput: the benchmark is ready
      (`python test-automation/suites/performance/large_files.py --size 20GB`, results in
      `test-automation/reports/performance/large-files.md`); still to run on a standard instance (measured so far on
      the 2-core build machine: 50 MB and 1 GB CSVs at about 30,000 records a second, memory flat)

**Done when:** a 20 GB CSV transforms on a standard instance without running out of memory, and the timing is in the benchmark.

### 21. Partner onboarding at scale 🟡
**Why it matters:** retail and manufacturing customers connect hundreds or thousands of trading partners, each with small differences.
- [x] Partner templates: `template: true` base integration, `extends:` with per-partner overrides (settings merge; mapping rules merge by target; `remove_fields`), `params` used as `$params.x`; template changes reach every partner
- [x] Bulk onboarding from a spreadsheet of partners (check first, then one change request per partner for approval)
- [ ] Partner self-service: a partner uploads a sample, sees the validation result and the mapped output before go-live
- [x] One-to-many: one internal message published to many partners in their own formats (with item 18 routing)

**Done when:** 50 retailers can be onboarded from one template and a partner list in a day.

### 22. Record matching and master data ✅
**Why it matters:** the same customer, product or supplier is spelled differently in every system.
- [x] Duplicate detection: exact keys, plus fuzzy matching (names, addresses) with a tunable threshold (`duplicates.fuzzy`)
- [x] Matching two lists (Matching screen / API): weighted fields, text/exact/email/phone/date methods, automatic and review thresholds, review queue, one-to-one pairing, blocking for large lists
- [x] Merge rules (survivorship): left, right, longest, newest per column; golden records export
- [x] Cross-reference table: one golden ID mapped to each system's ID, approved as a reference table and used by lookups; `fuzzy_ref()` for master-index lookups in mappings
- [x] Change detection: database sources send only rows past the watermark (item 15)

**Done when:** two supplier lists with different spellings produce one matched list with a review queue for uncertain matches.

**Industry problems assessment:** `docs/client/INDUSTRY_PROBLEMS.md` (internal) and the client document `docs/client/Parley industry problems and solutions.pdf` show which industry problems each item solves. Regenerate with `python docs/client/build.py`.

---

## I. Enterprise features (next 12 months)

Agreed 11 Dec 2026. Built one at a time, **in this order** (tier 1 first). Where Parley already has a
piece of an item, the item says so and builds on it.

Order changed on 11 Dec 2026: after item 35, **28 (regression testing) → 26 (Git) → 27 (promotion)**,
so that a merged pull request and a promotion can carry the regression result. 34 (replay) was designed
together on 23 Dec 2026, 26 (Git) and 27 (promotion) on 24 Dec 2026.

### Tier 1: visibility and developer trust

### 23. Integration dependency map ✅
**Why it matters:** customers of MuleSoft, IBM and TIBCO buy visibility, not only transformation.
- [x] A drawn map (Map tab) of systems, integrations, routes, partner templates and reference tables, built from the live configurations (`GET /api/v1/dependencies`)
- [x] A system name on each source and target (`inbound.system`, `outbound.system`), derived from the address when not given (API host, topic, queue, database, folder, mailbox)
- [x] Click a system: what breaks if it goes down: integrations that stop receiving (directly and through routes), systems not updated, integrations that can't deliver, and where that data comes from (`GET /api/v1/dependencies/impact`)
- [x] Click an integration: what feeds it, what it feeds, its template and reference tables, message volume and failures in the period
- [x] "Which messages reached Oracle?": a node's recent messages, and "open in Messages" filtered to all its integrations
- [x] Reference tables: which integrations use a table and which systems receive its values

**Done when:** an operator can answer "what breaks if SAP goes down?" in one click.

### 24. Data lineage ✅
**Why it matters:** auditors and banks want to see how a reported number was produced.
- [x] Field lineage of the running configuration: every output field's source fields and steps (transforms, code lookups, reference tables, calculations, defaults) (`GET /api/v1/lineage/{id}`; Map › integration › Field lineage)
- [x] Trace a field across integrations: back through the routers to the system that sent it, and on to the system it is delivered to (`GET /api/v1/lineage/{id}/trace?field=`). Routes hand on the router's input as received, so the trace follows the source fields through them
- [x] Lineage of one message: the actual values at each step, recorded while it was processed: source path and value, each transform, the reference table with its version and the key used, a calculation with its inputs and result; for routed messages, the whole flow (message › Lineage; `GET /api/v1/messages/{id}/lineage`). Masked fields stay masked; deleted with the payloads by the retention policy
- [x] `lineage.csv` in the audit pack
- [ ] Later: lineage into systems outside Parley (reports, data warehouses)

### 25. Impact analysis ✅
**Why it matters:** a renamed field can silently break a routed integration, a partner or a report; the approver should see that before approving, not after.
- [x] Where used (Map tab › "Where is a field used?", `GET /api/v1/impact/where-used?field=customer_name`): mapping rules that read or write it (request and response), partner integrations through their template, routes and filters, validation and duplicate checks, masked fields, input and output schemas, reference-table columns, format-directory entries, and the signed specifications that will need re-signing
- [x] Every change request shows its impact to the approver (Approvals › Config changes): fields removed, renamed, changed, added, no longer read and newly read; what breaks (output rules and masked fields still naming a removed field, the output schema, routed integrations when the source format or split changes, partners of a deleted template, routes to a deleted integration); where else the fields are used; a risk level (high / check / low)
- [x] The maker sees the same impact in the submit dialog before submitting (`POST /api/v1/impact/preview`), for edits and deletions
- [ ] Later: usage in downstream systems outside Parley (reports, data warehouses), once lineage (item 24) records them

### 26. Git integration ✅ (designed and built 24 Dec 2026)
**Why it matters:** banks' engineering teams want integrations reviewed, versioned and audited the same way as their code.

Agreed design (24 Dec 2026):
- **Master copy in both places, kept in step.** The customer's repository holds the history. An edit in Parley's screens opens a pull request; an edit made in Git arrives as a pull request. Nothing goes live outside a merged pull request
- **Pull-request review is the checker.** A merged pull request goes live, recorded in the audit log. The reviewer is matched to a Parley user **by email address** and must hold `integrations.approve` and not be the author; otherwise the merge waits for a Parley checker as today
- **Parley checks every pull request before review:** it posts the impact analysis (item 25) and the regression result (item 28) on the pull request as a comment and a status check. **Breaking differences fail the check, so the pull request can't be merged** until fixed or tested again
- **Webhook from Git** tells Parley about pull requests and merges. The webhook is signed with a shared secret kept by name only (env var or secret store), and Parley rejects unsigned or wrongly signed calls
- **Conflicts:** Parley's own edits are pull requests too, so a second change to the same integration must rebase in Git; Parley never overwrites the repository
- **In the repository:** integrations, partner templates and routes, reference tables, format-directory entries (the bank's own, never shipped by Parley), signed specifications and the business glossary. Secrets stay as names only, as today
- **Providers in the first version:** GitHub (incl. Enterprise Server), GitLab (incl. self-managed), Azure DevOps (Services and Server) and Bitbucket (Cloud and Data Center)

Built (24 Dec 2026):
- [x] Admin › Settings › Git integration: provider, API address (no built-in addresses), repository, branch, folder,
      Parley's address for links, token and webhook secret by name; Test connection; off by default
- [x] Layout: `integrations/<id>.yaml` (partner templates and routers are integrations), `reference-tables/` (rows as
      CSV, key as YAML), `formats/`, `specifications/` (latest signed-off), `glossary.csv`, `README.md`
- [x] Parley edit → branch `parley/change-<n>`, commit and pull request; can't be approved in Parley while it is open;
      nothing kept if Git can't be reached
- [x] Webhook (`POST /api/v1/git/webhook`, signed) → each changed integration file a change request (validated,
      impact, regression); comment and status check `parley/checks`; problems and breaking differences fail it; new
      commits replace the change, closing withdraws it; Check again for a missed call
- [x] Merge → approving reviewer matched by e-mail (active, may approve, not the maker) → live, with the pull request
      and merge commit on the version and in the audit log; otherwise waits for a Parley checker, said on the pull request
- [x] Export to repository (one pull request with what runs), Sync status, the commit and pull request on each integration
- [x] Table `git_pull_requests`, `change_requests.git_pr`, `integration_versions.git_commit` (upgrade 0016)
- [x] Tested against an in-memory host speaking each provider's API (all five), and end to end over the network in
      the api and ui suites; not yet against the real hosted services (to do with a pilot's repository)
- [ ] Later: reference tables, formats and the glossary read back from Git (today written by Parley only); Bitbucket
      Data Center deletions through its API; per-environment branches (item 27)

### 27. Environment promotion (CI/CD) ⬜ (designed 24 Dec 2026)
**Why it matters:** banks move every change through Dev → Test → UAT → Production and must show what passed at each step.

Agreed design (24 Dec 2026), built on item 26:
- **A branch per environment** (e.g. `dev`, `test`, `uat`, `main`); each Parley environment follows its own branch.
  Promoting is a pull request from one branch to the next, reviewed like any change
- **Approval:** any pull-request reviewer with `integrations.approve` who is not the author, also for Production (as item 26)
- **Settings that differ per environment** (target addresses, secret names, schedules, alert rules) in override files
  in the repository (`environments/uat.yaml`, …) that change only named values; the integration is identical everywhere
- **Reference tables:** structure (columns, rules) promoted with the change; rows can be overridden per environment
- **Gates before a promotion can be merged** (each a status check on the pull request):
  - regression test on the target environment's recent messages; breaking blocks
  - a signed-off specification for exactly that configuration
  - every saved test case keeps its output
  - time in the environment before without failures: **30 days by default**, changeable per integration
- **Air-gapped production:** fallback to a signed bundle; UAT exports the merged `main` as a bundle, production
  imports it and checks the signature and the commit before it goes live

To build:
- [ ] Environment settings: which branch an environment follows, its override file, its place in the chain
- [ ] Promotion pull requests with the four gates as status checks
- [ ] Override files merged at load time; reference-table rows per environment
- [ ] Signed bundle export and import for air-gapped production
- [ ] Command-line tool and API for pipelines; promotions in the evidence pack (37)

### 28. Regression testing ✅
**Builds on:** the use-case library and format catalogue runners, message repair and resend.
- [x] Every submitted change to an integration is rerun on its recent real messages (default the last 500 of 30 days; identical inputs once) through the live and the proposed configuration, without delivering; compared field by field (routers: the routes taken). Two fresh runs are compared, so masked inputs and reference-table updates cause no false alarms; values that change every run (`now`, generated ids) and paths in `regression.ignore` are left out
- [x] Result in the change request for the approver: "Tested on 500 messages: 498 same, 2 different values", each differing message with field, before and after (masked fields stay masked), messages that now fail or now pass; verdict safe / check / breaking; "Test again"
- [x] Before approval (Admin › Settings › Regression testing): don't show, show the result, or differences must be confirmed by the approver (recorded in the audit log)
- [x] The maker can test before submitting ("Test on recent messages" in the submit dialog)
- [x] Saved test cases per integration (message › "Save as test case"; integration › Tests; Testing › Test cases): every change must keep their output; also runnable on the live configuration
- [x] A change to a partner template is tested on every partner that extends it
- [x] Regression tests screen (Testing › Regression tests): every run with its verdict, progress while running, a live timer and the time taken; click a run for every difference; links from the submitted change, the change detail, Settings and Envoy
- [x] Run regression…: choose the pending changes to test (select all / none), or test all pending changes; they run one after another in the background (`POST /api/v1/regression/batch`, `GET /api/v1/regression/pending`)
- [x] Envoy: "is change 12 safe?", "run the tests for td-swift-mt103"
- [x] API: `POST /api/v1/regression/run`, `GET /api/v1/regression/runs[/{id}]`, `/api/v1/regression/cases`
- [ ] Later: run on promotion (item 27); replay of a whole period (item 34)

### Tier 2: operations and security

### 29. Canonical data model framework ⬜
**Why it matters:** MT103, pacs.008, NEFT, FAST and MEPS+ all map to one "Parley Payment"; fewer mappings, faster onboarding, harder to copy.
- [ ] Canonical models as versioned, approved definitions (payment, order, invoice, shipment, patient, customer)
- [ ] Integrations map format → canonical and canonical → format; Parley composes the two
- [ ] Validation and business rules written once on the canonical model

### 30. SLA monitoring ✅
**Why it matters:** banks buy business service levels ("the payment file by 10:00", "delivered within 10 minutes"), not message counts.
- [x] End-to-end time per message: received → final status (delivered, routed, failed…), including retries and review waits (`completed_at`, `end_to_end_ms`); the whole flow's time for routed and reviewed messages; shown in the message list and detail
- [x] SLAs per integration, so per partner (`sla:`): `deliver_within_minutes` with `warn_percent`, and `arrivals` ("Morning payment file by 10:00", days, time zone, minimum count, warning window)
- [x] Green (met) / amber (at risk) / red (breached) / grey (not due) on the dashboard, with on-time % and the 95th-percentile time (`GET /api/v1/sla`); messages rejected for the sender's input are listed, not counted
- [x] Alerts before and at breach: alert rules of kind `sla` (e-mail, Teams, Slack, webhook), once per SLA per hour (delivery) or per day (arrival); threshold 2 = breaches only; every event in the audit log
- [ ] Later: SLA reports per month for clients, business calendars (public holidays), per-partner SLA tables

### 31. Business metrics dashboard ✅
**Why it matters:** executives want "SGD 120M, 22,000 payments, 7,000 invoices", not "messages processed".
- [x] Business measures per integration (`metrics:`): a kind (Payments, Invoices, Orders…), what counts (`items`, e.g. `batch.payments[*]`, or the message), the amount and the currency (a path or a fixed `currency_code`), read from the input or the output
- [x] Recorded when a message is transformed; only messages that went through count (failed and dead ones don't)
- [x] Dashboard "Business" row: total value in one reporting currency, a tile per kind with its count and value, and value by currency; same period selector as the operations view (`GET /api/v1/business`)
- [x] Only for people with the `business.view` permission: the admin role by default; an admin can give it to another role (e.g. an "Executive" role) in Roles and permissions
- [x] Reporting currency and FX reference table set in Admin › Settings; rates come from the customer's own approved reference table (dated rates use today's rate); currencies without a rate are shown, not guessed
- [ ] Later: trend chart per kind, per-partner and per-tenant breakdowns, scheduled e-mail summary for executives

### 32. Data masking and field-level encryption ✅
**Builds on:** `mask_fields` (stored copies masked today).
- [x] `protect_fields` per integration (e.g. `[account, nric, passport]`): values are encrypted (AES-256-GCM) in every stored copy — request, transformed, target response, response, lineage, saved test cases, repairs
- [x] Shown masked everywhere on screen and in the API (`XXXX-XXXX-9012`; `protect_show: last4 | first2last4 | none`)
- [x] Resend, scheduled retries, bulk resend, four-eyes repairs and regression tests decrypt and use the real values; an edited payload can keep the masked values as shown
- [x] Keys outside the database: `UT_DATA_KEY` (+ `UT_DATA_KEY_ID`, `UT_DATA_KEYS_OLD` for rotation); without it a fallback key is used and Admin › About warns
- [x] New permission `data.unmask` (admin only by default): "Show protected values" needs a reason and is recorded in the audit log as `data.unmasked`
- [x] Data maintenance › Protected fields: pick a field (from fields seen in mappings and recent messages, or typed) and where it applies: all integrations, chosen integrations, or one message; optionally also protect messages already stored (background job with progress). Select a value in a message › "Protect this field". New permission `data.protect` (admin only by default); no approval step, every change in the audit log
- [x] Re-encrypt stored values after a key rotation (18 Dec 2026): `POST /api/v1/protection/rekey` (administrators,
      background job with progress, audited) finds every stored value still under an older key in messages, repairs,
      test cases, regression runs and events, and re-encrypts it with the current `UT_DATA_KEY`; values whose key is
      no longer configured are left and counted. `GET /api/v1/protection/keys` shows which keys stored values use and
      which old keys can be removed from `UT_DATA_KEYS_OLD`. Tested on SQLite and PostgreSQL
- [ ] Later: masking rules by role for other fields

### 33. Secrets manager support ✅
- [x] One lookup for every password, key and token: environment variable first, then the managers in `UT_SECRETS_PROVIDERS` (in order)
- [x] HashiCorp Vault (KV v2; token, AppRole or Kubernetes sign-in; namespace and private CA), AWS Secrets Manager (one JSON secret and/or one secret per name; VPC endpoints), Azure Key Vault (managed identity)
- [x] Configs keep naming secrets as today (`password_env: CORE_DB_PASSWORD`), so a secret moves into Vault without changing any integration
- [x] Platform secrets too: database URL, `UT_SECRET_KEY`, `UT_DATA_KEY` (item 32), admin token, SSO client secret, SMTP password, Envoy model key
- [x] Cached (`UT_SECRETS_TTL`, default 5 min); if a manager can't be reached the last value is used
- [x] Admin › Settings › Secrets: where each needed name is found and which integrations use it, never the value; "Check again" after rotating (audited)
- [ ] Later: CyberArk Conjur; per-tenant secret paths

### 34. Replay and system migration 🟡 (designed together 23 Dec 2026)
**Why it matters:** when a vendor replaces system B with C (or a new system D joins), C needs the history. Parley
already holds every message A sent, so the migration runs through Parley instead of by hand.
Decisions (23 Dec 2026): replay first, then reconciliation (item 50) to prove C matches; no approval step, the
person confirms on the screen; chosen by source system and date range, run in the background in batches; the
targets are chosen for each replay, so a later system (D) can be given the same history.
- [x] Replays (23 Dec 2026): Data maintenance › Replays › New replay…: source system (or the integrations its messages came
      in through), date range in the user's own days, one or more target integrations (each must read the
      messages' format), messages that went through (optionally failed ones too), messages per batch and an
      optional limit per second. **Check first** maps every message through every target without sending or storing
      anything and groups the failures by cause; **Start replay…** asks to confirm, then the background job (once
      across instances) sends them oldest first, batch by batch, carrying on from where it stopped after a restart;
      pause, resume, cancel; progress, sent, failed (by cause), already sent, input not stored. Each replayed
      message is a normal message of the target (channel `replay`, linked to its original) with its mapping,
      checks, delivery, retries and repair; one already replayed to a target is not sent there again. Messages
      Parley made itself (routed, resent, merged, undone) are not replayed, their originals are. Audited
      (`replay.started`, `.paused`, `.resumed`, `.cancelled`, `.finished`). Table `replay_jobs` (upgrade 0012).
      `/api/v1/replays`
- [ ] Snapshot of B's current data (database or API source, item 15) before the delta replay, for changes made
      inside B that A never sent
- [ ] Parallel run: A to B and A to C side by side for a period (routing to both works today), compared with a
      reconciliation, then cut over: a guided screen for it
- [x] Reconciliation of C against B (item 50, 23 Dec 2026): an extract of B (uploaded, or B's database) against
      what Parley delivered to C (messages side), with fixes sent to C
- [ ] Later: an idempotency key sent to the target with each replayed message; the latest state per record only

### Tier 3: AI assistance and evidence

### 35. Envoy (assisted mapping): mapping drafts, rules from plain words, gap suggestions ✅
**Builds on:** item 17 and the smart matcher. AI stays optional and is never marketed as the engine.

**Decisions**
- Off by default. Only an administrator (roles.manage) can switch it on, name it and choose the engine. People also need the `assist.use` permission, which the administrator grants per role. When it is off, every assist call is refused and people use the manual mapping screens and format directory as before.
- Offline first, because many banks allow no internet in production:
  - **Built-in engine** runs inside Parley with no model and no network: the offline matcher, checks on the samples (dates, lengths, codes, paise/cents, zero padding) and a phrase reader for rules. Always available; also the fallback.
  - **Model inside the bank's network** (35.2): an OpenAI-compatible server the bank runs itself (Ollama, vLLM, llama.cpp), installed from files copied in, with no internet. Hosts outside the bank's network are refused unless the administrator allows them. Only field names go to the model unless the administrator allows samples.
- Every suggestion carries a confidence and a reason; nothing is applied until a person accepts it, and accepted rules go through maker-checker. Every use is in the audit log.

**Phases**
- [x] 35.1 Admin switch, `assist.use` permission, built-in engine and API: draft mapping (`POST /api/v1/assist/draft-mapping`), rule from plain words with a preview (`POST /api/v1/assist/rule`), gap suggestions (`GET /api/v1/assist/gaps/{comparison}`), e.g. "Missing DebtorAccount; suggested source AcctNo; confidence 92%"
- [x] 35.2 The bank's own model, set up by the administrator when switching Envoy on (Ollama, vLLM, llama.cpp, LM Studio or any OpenAI-compatible server): load the model list, test the connection, and Envoy is switched on only if the test passes. Public addresses refused unless allowed; API key from an environment variable; field names only unless samples are allowed; every answer checked (fields exist, transforms known, calculations compile, unknown keys dropped, confidence capped at 95%); the model is asked only where the built-in engine is unsure; built-in fallback when it is unreachable
- [x] 35.3 Screens: Envoy tab (draft a mapping with tick boxes, confidence and reason, copy as YAML or create a draft integration for approval; rule from plain words with a preview), "Ask Envoy" in the gap report (ticked suggestions replace the TODO values), set-up dialog in Admin › Settings
- [x] 35.4 Installation guide for banks with no internet (`docs/ENVOY.md`): Ollama, vLLM and llama.cpp offline, model choice and licences, sizing, network rules
- [x] 35.5 Envoy assistant: a chat panel on every screen (not a menu tab) that does work from plain words: find messages, explain a failure, resend one or all failed messages, run a poller, SLA status, business value, what breaks if a system goes down, where a field is used, trace a field, pending work, write a rule, draft a mapping, open screens. The user's own permissions apply; changes are shown as a card and run only after Confirm, through the normal API; Envoy never approves. Built-in reader first; the bank's model only for requests it doesn't recognise, without message contents (`POST /api/v1/assist/chat`)
- [x] 35.6 Envoy buttons (go-between mark) on the screens where it can help: dashboard, messages, a failed message, integrations, the Map, approvals, gap analysis; the mapping workbench opens over any screen
- [ ] Later: measure acceptance (share of suggestions accepted, built-in vs model); Envoy drafts of specification text

### 36. Partner self-service portal ⬜
(Same as the open point in item 21.)

### 37. Regulatory evidence pack ✅
**Builds on:** the audit pack (item 1).
- [x] One ZIP for a period and a scope (all integrations or some), prepared for MAS TRM, RBI, ISO/IEC 27001:2022 or internal audit (Admin › Audit › Evidence pack, `POST /api/v1/evidence/pack`)
- [x] Branded cover report: control areas (change management, testing, access, segregation of duties, data protection, secrets, audit-trail integrity, operations, lineage) with what the evidence shows, ISO 27001:2022 Annex A references, and a "your reference" column for the bank's own framework
- [x] Exceptions found automatically: configs not matching a signed spec, own approvals, approved changes with no regression run or with accepted differences, users without 2FA, missing secrets, data key kept in the database, broken audit chain
- [x] Per integration: running config, approved versions, signed specs, approvals, sign-offs, lineage, and for the period the changes, regression runs with results, test cases, message figures, repairs, resends and sample messages (masked/protected values stay masked)
- [x] Platform: version, policies, users and roles (access review), sign-in log, audit log and its integrity check, unmask log, secrets by name, data-protection key id
- [x] Deployment history: every approved change that went live in the period (until promotion between environments, item 27, is designed)
- [x] Signed manifest (SHA-256 per file, HMAC signature); "Check a pack" / `POST /api/v1/evidence/verify` says whether anything was changed
- [ ] Later: clause numbers for MAS TRM and RBI once the bank's compliance team confirms the mapping; scheduled quarterly packs

---

## J. From the market scan (11 Dec 2026): to do later

Gaps found in what customers report about MuleSoft, Boomi, IBM App Connect and Informatica that Parley
does not cover yet. Already covered and not repeated here: up-to-date documentation (1, 24), impact
analysis (25), message journey (24, 30), business dashboards (31), light MDM (22), evidence packs (37),
dependency map (23); replay (34), canonical models (29), Git (26) and promotion (27) are already listed.

### 38. Step trace for failed messages ✅
- [x] A failed message keeps the steps up to the one that failed: the fields already mapped, and for the failing field its source, each step (prepare, lookups, reference table, live lookup, transform) and the error
- [x] "Where it stopped" on the message: each stage (received, input checks, read, mapping, write, output checks, routing, delivery) done, failed or not reached, like a debugger; also in `GET /api/v1/messages/{id}/lineage` (`step_trace`)

### 39. Schema drift detection ✅
- [x] Every night (with the compliance check) and on demand, each integration's recent messages (7 days) are compared with the 30 days before, field names only: a field the mapping reads that stopped arriving (was in ≥ 80%, now ≤ 10%), and new fields (in ≥ 50% of recent messages, never before); needs 10 messages in each period
- [x] A missing field gets a suggested replacement among the new fields (built-in matcher: "customerName stopped arriving; fullName is new, 75% match"), and the other integrations reading the same field from the same sender or template are listed
- [x] Quality checks › Schema drift: open, dismissed and resolved findings; **Propose fix** turns the suggestion into a normal change request (maker-checker); **Dismiss as expected** with a reason; findings resolve themselves when the shape returns; alert rules of kind `schema_drift`; all audited (`/api/v1/drift`)
- [x] A new version of a format in the directory shows what changed from the version before (added, removed, now mandatory, shorter, other type, codes no longer allowed) and the integrations that use it with a risk (high / check / low) and why, on the format and in its approval (`GET /api/v1/formats/{id}/version-impact`); integrations are linked by `directory: {source|target: family}`, set by accelerators, or by a comparison

- [x] Watch the partner's published definition, not only its messages (23 Dec 2026; complaint scan: "a Salesforce
      upgrade created duplicate orders"): `api_definition: {url, operation, secret}` on an integration that calls or
      polls an API; its OpenAPI (2.0 / 3.x, JSON or YAML) or WSDL is fetched every night and on demand (or uploaded in
      air-gapped installs, no url) and compared field by field with the version the integration was built on; each
      change (field removed, now mandatory, shorter, other type, codes dropped, operation gone) opens a schema-drift
      finding of kind `api` before any message fails, high risk when it hits what Parley sends or a mapped field;
      Propose fix for a renamed field, with the regression test started on recent messages; Accept new definition
      (reason required) resets the baseline; table `api_definitions` (upgrade 0011); all audited (`/api/v1/api-watch`)
- [ ] Envoy drafts the fix for an API definition change where Envoy is switched on

### 40. Continuous compliance check ✅
- [x] Every night (time and time zone in Quality checks › Compliance, default 02:00 Asia/Singapore) and on demand, each running integration is compared with its last approved version and its signed-off specification: compliant, no signed spec, or not as approved (changed after approval, never approved, can't be read, approved but not running)
- [x] Evidence per integration: fingerprints, the approved version (change, maker, checker, when), the signed spec (version, signers, when) and the lines that differ; drift found for the first time is marked "new"
- [x] Alert rules of kind "compliance" (threshold 2 = new drift only); every check and every new drift in the audit log
- [x] History in Quality checks › Compliance; the evidence pack (37) includes the checks of the period, the last result and its drift as exceptions (`/api/v1/compliance`)
- [x] Adopt as baseline: integrations that were running before maker-checker (or changed outside it) are proposed, unchanged, as their approved version; one change request each (action `baseline`, reason required), approved by a different person in Approvals, who sees the whole configuration (`POST /api/v1/compliance/baseline`)

### 41. Failure clusters and likely cause ✅
- [x] Failed messages grouped by cause: the stage and the error with its values (codes, numbers, ids) taken out; each group with its count, first and last seen, the integrations and senders, the values that varied ("999 ×412, 777 ×3") and whether it is new (not seen in the 30 days before)
- [x] A likely cause and a suggested fix from built-in rules: codes missing from a reference table, a table that doesn't exist, input that can't be read or breaks the checks, duplicates, the target down, refusing credentials, moved (404) or rejecting the content; an open schema-drift finding (39) for the same integration is named as the probable cause
- [x] Dashboard › "Why messages are failing" with actions: open the messages, reference tables, schema drift, secrets, and resend a group that failed at delivery; Envoy answers "why are messages failing?" (`GET /api/v1/failures/clusters`)

### 42. Integration health report ✅
- [x] Quality checks › Health report for the last 30, 60 or 90 days: integrations with no traffic (and switched-off ones still configured), connectors that brought in or delivered nothing, active reference tables no integration uses, integrations pinned to an older format version and old versions nothing uses, near-duplicate mappings (80%+ of field rules the same, partner templates excluded), and running configurations no signed-off specification matches
- [x] Each finding says what to do, with a link to the right screen; nothing is changed by the report. Download as CSV (`GET /api/v1/health-report`, `/api/v1/health-report.csv`)
- [x] Sent on the 1st of each month with the nightly check to alert rules of kind "Health report"

### 43. Test data generator ✅
- [x] Up to 1,000 valid and 1,000 invalid messages from a format-directory entry, an integration's source format (`directory.source`) or an uploaded XSD / JSON Schema. Valid ones obey every rule (mandatory fields, lengths, types, code lists, patterns); each invalid one breaks exactly one rule and is labelled with it. Fictional values, made on the server; the same seed gives the same messages
- [x] Format directory › Test data… (and Test data from a schema…): download a ZIP (`valid/`, `invalid/` named by the rule broken, `manifest.csv`), or try them on an integration without storing or sending anything: valid messages it failed and invalid ones it accepted (`POST /api/v1/testdata/generate`, `/api/v1/testdata/download`)

### 44. Business glossary ✅
- [x] Data maintenance › Business glossary: a term with its definition, owner and the field names it covers (Dbtr.Nm, CustomerName, ClientName → "Customer legal name"); a field matches when its path ends with a name, the most specific name wins, and a name belongs to one term only
- [x] Shown in specifications (a Business term column and a glossary section; signed specs stay as signed), field lineage and where-used, where searching a term searches all of its names
- [x] "Fields without a term": mapped fields no term covers, most used first, with Add to term; CSV import and export (`/api/v1/glossary`, `/coverage`, `/export.csv`, `/import`). Fits with canonical models (29) later

### 45. Stage timings per integration ✅
- [x] Every message records where its time went: validation, reading the input, mapping, live lookups, writing the output, XSLT, partner response (delivery), retries (failed attempts and pauses), response mapping, and storing and routing
- [x] Integration › Timings: average time per message by day (by hour for the last 24 hours) stacked by stage; average and 95% per stage against the period before, with what changed ("Slower by 95% than the period before, mostly partner response") and how many messages needed more than one delivery attempt (`GET /api/v1/timings/{integration}?days=7`)

---

## K. From the customer-complaint scan (23 Dec 2026)

What customers of iPaaS (MuleSoft, Boomi, Workato, Celigo, Zapier), catalogs and semantic layers, and ETL /
streaming tools complain about most, checked against this roadmap. Already covered, so not repeated:
- Pricing by operation: flat price per environment (item 11; forecastable cost added there).
- Upstream changes break flows: schema drift with Propose fix (39), impact analysis (25), regression on real
  messages (28), duplicate checks (7). Watching the partner's API definition is added to item 39.
- Retries, dead letters, alerts done by hand: built in (6, 41); backfills are replays (34, built 23 Dec 2026).
- Late schema-drift detection: item 39 (nightly and on demand).
- Catalogs that go stale: Parley's specification, lineage, glossary and dependency map are built from the running
  configuration, so they can't drift from it (1, 23, 24, 44).
- Policies in the catalog that aren't enforced at runtime: maker-checker, protected fields, validation and rules
  are enforced in the message path (2, 7, 32).
- Legacy formats: COBOL copybooks and EBCDIC (19), SAP IDoc files (15); more legacy sources added to item 15.

### 50. Reconciliation and two-way sync ✅ (23 Dec 2026)
**Why it matters:** "tight two-way integration of two systems" is where iPaaS tools break down; most leave conflict
resolution to the customer. Builds on record matching (22) and the dependency order (18).
- [x] Reconcile two systems on demand or on a schedule (ERP ↔ e-commerce, CRM ↔ warehouse, core banking ↔ payments
      hub): each side a read-only database query, an API (JSON, page by page, same host), Parley's own messages of an
      integration (input or output, last N days, the latest per key) or a file uploaded for the run; matched by key
      (one or more fields); compared field by field with a tolerance (number: amount; date: days; text: spaces,
      case); records only in one, records that differ, repeated keys and records without a key counted
- [x] Two-way sync without echoes (`echo_of` on the integration carrying B's changes back to A): a record B sends
      back with the same key and values Parley delivered to it within the window is kept with status `echo` and not
      sent again; a real change in B goes through
- [x] Who wins per field: left, right, newest (each side's last-changed field), ask (decided on the screen: left
      wins, right wins, ignore) or report; mixed winners wait for a person; missing records reported or copied;
      all audited
- [x] Fixes sent as normal linked messages (channel `reconcile`): the winning record as read in the run, through the
      integration that updates the other system (`resync.to_right / to_left`), after confirming or automatically
      after each run (`resync.auto`); nothing sent twice; records kept with a run encrypted with the data key,
      protected fields shown masked; alert rules of kind `reconciliation`. Operations › Reconciliation;
      `/api/v1/reconciliations`; tables `reconciliations`, `reconciliation_runs` (upgrade 0013)
- [ ] Later: a person's edit of a single value before sending; deleting records Parley found only in one system
      (today reported, to be deleted in the system itself)

### 51. Debug one step, change many integrations at once ✅ (23 Dec 2026)
- [x] Run steps (integration › Flow › Run steps…): an integration's steps on one stored message or a pasted sample,
      delivering nothing; each step done / failed (with the error) / skipped / not run, with the input read, the
      check results (also in warn mode), the output and each field's value, the routes that would be taken and what
      would be sent where; stop after any step; start at the mapping or at the output checks; optionally with the
      configuration as edited and not yet saved. Nothing stored, routed, queued, merged; live lookups called (read
      only); masked and protected values shown masked; audited (`integration.steps_run`)
- [x] Change many (Integrations ▾ › Change many integrations…): rename a field, replace text (e.g. a base URL) or rename a secret
      in every integration that has it; preview with each changed line, places and risk; one change request per
      integration linked as a change set (column `change_requests.change_set`, upgrade 0014), each tested on recent
      messages; approved or rejected at once from Approvals with the usual checks (not the maker, regression gate,
      signed spec); comments and layout kept, the id never changed; audited (`change_set.submitted / approved /
      rejected`)
- [ ] Later: run steps from a chosen step with an edited intermediate value; Envoy suggesting change sets

### 52. Agents as governed users (MCP) ✅ (23 Dec 2026)
**Why it matters:** AI agents pick one of several conflicting definitions and give confident, wrong answers; the
catalogs that survive "expose metadata as MCP tools, not just as a web UI". Builds on Envoy (35), lineage (24),
the glossary (44) and roles.
- [x] Parley as an MCP server (`POST /mcp`, streamable HTTP, JSON-RPC 2.0; checked with the official MCP client):
      14 tools: integrations, configuration, flows, messages (payloads masked), message and field lineage, field
      trace, where used, glossary, failure clusters, what breaks; with a proposing token, run steps and propose
      change. The person's own permissions, checked again on every call; tools the person can't use aren't listed
- [x] Off by default (Admin › Settings › AI agents); permission `agents.use` per role; agent tokens per person
      (user menu › Agent tokens: read or propose, up to 90 days, shown once, revocable by the person or a user
      administrator; long-lived sessions of kind `agent`, upgrade 0015, valid only at /mcp); never approves,
      resends, deletes or unmasks; a proposed change is a normal change request with the person as maker, tested on
      recent messages; cross-origin requests refused
- [x] Every agent call in the audit log (`agent.tool_called` / `agent.tool_refused`, with the person and the token's
      name); tokens created and revoked audited; data-residency note and hardening checklist updated
- [ ] Later: OAuth sign-in for agents (instead of tokens); MCP resources and prompts; per-token rate limits

### 53. Cost per integration ⬜
**Why it matters:** per-volume pricing punishes the flows that succeed, and nobody shows unit economics a CFO can
read. Builds on stage timings (45) and business metrics (31).
- [ ] Cost per integration and per partner: processing time, outbound calls, bytes sent and stored, and the share of
      the environment's cost, from rates the customer sets
- [ ] "This integration costs X a month and serves N consumers": monthly report, and an alert when it jumps

### 54. Data contracts ⬜
**Why it matters:** data quality is found by alerts after the fact, not stopped before it reaches consumers.
Builds on validation (7), SLAs (30), regression (28) and environment promotion (27).
- [ ] Each consumer of an integration declares what it relies on: fields and types, freshness, volume range,
      reconciliation tolerance
- [ ] Checked on every message and continuously; a change that would break a contract is blocked at approval (and
      at promotion, once item 27 exists)

### 55. One meaning across systems ✅ (23 Dec 2026)
**Why it matters:** "each system is internally consistent, but across systems, nothing agrees"; the same customer
is never linked across the estate. Builds on the glossary (44), record matching (22) and canonical models (29).
- [x] Definition conflicts (Business glossary › Definition conflicts): every rule writing a field a glossary term
      covers, reduced to its meaning in business terms (terms or fields read, calculation, lookups, values, defaults);
      a term written more than one way listed with each way's integrations; the way most use proposed as the single
      definition (a tie says so), with the integrations that would change and where the term is used (25); a data
      owner agrees a way or accepts one as intended (reason); decisions kept per term and audited; integrations
      changed only through the normal approval (or Change many, 51). No new table
- [x] Entity graph (Business glossary › Find an entity): any id from any system, or a golden id, followed through the
      cross-reference tables (22), also across tables, to its id in every system, with the integrations connecting
      each system and the recent messages that mention it; MCP tools `definition_conflicts` and `find_entity` (52)
- [ ] Later: drafting the rule change for each integration that differs (its own source fields for each term);
      canonical models (29)

### 56. Connector kit ⬜
**Why it matters:** the long tail of niche and legacy apps means waiting on a vendor's connector roadmap.
- [ ] Customers add their own connector (a small, documented interface; packaged, signed and approved like a
      configuration), with Test connection and the dependency map working for it
- [ ] A test harness to prove a new connector before it is used

### 57. Data in every language: French, Thai, Greek, Arabic, Chinese 🟡 (agreed and mostly built 25 Dec 2026)
**Why it matters:** banks in Southeast Asia, the Gulf, Greece and France exchange names, addresses and remittance
text in their own scripts. Parley must read, check, map, match, store, show, document and deliver them without
losing or garbling a character, and stop (not guess) when a target can't carry them.

Found on 25 Dec 2026 by running real text in the five languages through every path: encodings named on the
integration, JSON / XML / CSV / YAML / Excel and storage already work. Broken: the HTTP `charset` ignored;
fixed-width files measured only in characters (Chinese legacy files count bytes); cutting text (`max:`) can drop a
Thai tone mark or Arabic vowel; record matching and fuzzy duplicates drop every non-Latin letter; mapping
suggestions only know English field names; Arabic-Indic digits, French `1 234,56` and Thai Buddhist years not
read; é written two ways treated as different text; SWIFT MT and other restricted formats accept Arabic or Chinese
without a word; generated PDFs show boxes for Thai, Arabic, Chinese and some Greek.

Decisions (25 Dec 2026):
- **Restricted formats** (SWIFT MT, CBPR+ restricted set, EDIFACT UNOA/UNOC, a legacy system's character set):
  a value that can't be sent stops the message for repair with the field named and a suggested transliteration
  (张伟 → Zhang Wei). The operator's fix becomes a **rule**: next time the same value is replaced automatically,
  recorded on the message. Nothing is transliterated without a person first deciding it
- **Chinese:** Simplified and Traditional (mainland, Singapore, Taiwan, Hong Kong; 张伟 and 張偉 the same name; Big5)
- **Cross-script matching** (Zhang Wei ↔ 张伟, Mohammed ↔ محمد, Georgios ↔ Γεώργιος): an option per match field
- **Also in scope:** field-name dictionary for mapping suggestions in all five languages; OCR of scanned
  documents in all five; Parley's screens translated into French, Thai, Greek, Arabic (right to left) and Chinese

Phases:
- [x] 57.1 Text basics: HTTP `charset` honoured; `encoding: auto`; one Unicode form (NFC, Thai ำ one way); fixed-width
      lengths in characters, bytes or display columns; cutting never splits a letter from its marks; numbers in any
      script's digits with French and Arabic separators; Thai Buddhist years and month names in five languages
- [x] 57.2 Restricted character sets: SWIFT X automatically for SWIFT MT; `swift_z`, `cbpr`, EDIFACT UNOA / UNOB /
      UNOC, `latin1`, `ascii`, `custom`; a value outside stops for repair with a suggested spelling; Fix characters…
      saves fix rules (encrypted, keyed hash, audited) applied next time; Operations › Fix rules (upgrade 0017)
- [x] 57.3 Matching in every script and, with `across_scripts`, across scripts (duplicates, record matching, lookups)
- [x] 57.4 Field-name dictionary for mapping suggestions in the five languages
- [x] 57.5 Noto fonts embedded in PDFs, Arabic shaped and right to left; Word exports right to left; values on screen
      in their own direction
- [x] 57.6 OCR language packs in the image, servers and CI; `ocr_language` by language name; document amounts and dates;
      lines of Arabic letters alone (names, addresses) kept, where Tesseract's noise filter dropped them
- [x] 57.7 Screens in French, Thai, Greek, Arabic (right to left), Chinese Simplified and Traditional (Traditional
      made from Simplified with Taiwan phrasing): a language per person (upgrade 0018), catalogues of about 1,400
      entries each, data never translated
  - [ ] The long help paragraphs (about 200; French has a quarter of them)
  - [ ] Review of every catalogue by native speakers before a customer sees it
  - [ ] Error messages from the server and generated documents in the person's language
- [x] Checks in each language in the dev tests (72), the api suite (charset to fix rule, five encodings) and the ui
      suite (Fix characters, screens in every language)
- [ ] Use cases in each language (payments, KYC names, invoices) in the use-case library

### 58. Incidents ✅ (asked for, agreed and built 25 Dec 2026)
**Why it matters:** operations teams run on incident numbers. Every problem Parley finds should be a numbered
incident that says where it happened, why and how to fix it, and can sit in the bank's own Jira or ServiceNow.

Agreed (25 Dec 2026): one incident per failed message; incidents open automatically for failed and dead messages,
drift and compliance, connectors and jobs (SLA breaches not in the first version); Jira (Cloud and Data Center),
ServiceNow and a generic webhook; one way (Parley to the tool).
- [x] Incidents menu: one INC number (INC000001…) per failed, dead or rejected message (a resend that fails again
      joins the same incident); schema drift and partner API changes; a configuration not as approved or without a
      signed specification; a polling source that fails; a background job that fails; a reconciliation that fails
      or finds differences; a secret an integration needs that can't be found. Checked every 15 seconds, once
      across instances (compliance, reconciliations and secrets every 5 minutes); Check now
- [x] Each incident: where it happened (a link that opens that screen: the message, the integration, the drift
      finding, the compliance check, the reconciliation, Settings › Secrets), why and the likely fix (the failure
      rules of item 41, plus the character-set stop of 57.2), what Parley saw, occurrences, history
- [x] Closes itself when the problem goes away (the message or a resend of it delivered, the finding closed, the job
      or source working, the secret found); reopens if the message fails again after being resolved
- [x] People work on it (new permission `incidents.manage`: operators, approvers, administrators): assign, start
      work, notes, resolve with how, reopen; all audited
- [x] Fix with Envoy, when Envoy is switched on and the person may use it: Envoy checks first and proposes one action
      run through the normal API with the person's own permissions after they confirm: the suggested spellings
      saved as fix rules and the message resent (character set); a resend once Test connection shows the target
      answers again (and no resend while it doesn't); the mapping fix proposed as a change request (drift); the
      poller run once the source answers. Envoy never approves
- [x] Admin › Settings › Incidents: Parley only, or also raised in Jira (Cloud: e-mail + API token; Data Center:
      personal access token; project, issue type, optional transition when resolved), ServiceNow (incident table;
      user + password or OAuth token; assignment group, caller, category, close code) and a webhook (JSON, signed
      with HMAC-SHA256 when a secret is named); automatically for each new incident (from a minimum severity) or
      only when a person raises it; Test per tool; credentials by secret name only
- [x] One way: Parley creates the ticket and adds its updates (status, assignee, notes, resolution; Jira transition,
      ServiceNow state Resolved); a tool that can't be reached is retried with back-off and its error shown. What
      leaves Parley: number, title, severity, kind, integration, why, likely fix, occurrences, a link back
      (`#incident/INC…`); never payloads; a failed message's error with values, bracketed text and non-Latin
      words taken out
- [x] Table `incidents` (upgrade 0019); `/api/v1/incidents…`; deep link `#incident/INC000123`; open count on the
      menu (red when any is high); screens in the six languages of item 57
- [x] Checks: 8 dev tests (fake Jira, ServiceNow and webhook), the api suite (incident, fix plan, work on it, a real
      webhook gets the incident and its resolution, no customer data), the ui suite (list, link to the message,
      Fix with Envoy resolves it, settings)

- [x] 58.1 Categories and Microsoft Teams (asked for and built 25 Dec 2026): four categories instead of high / medium /
      low, set by rule and changeable by a person (kept when Parley would set another): **fatal** (message dead
      after its retries, missing secret), **critical** (target or source not answering, a mapped field stopped
      arriving, high-risk API change, configuration changed outside approval, failing job), **major** (other failed
      messages, reconciliation), **minor** (new unmapped field, no signed spec); upgrade 0020 renames existing
      incidents (high → critical, medium → major, low → minor). Teams rules (up to 20) post one Adaptive Card per
      **new** matching incident in a channel through its Workflows webhook (address kept as a secret, by name),
      filtered by category, kind, integration (wildcards) and partner (system names); independent of Parley only /
      Jira / ServiceNow, and the card waits briefly for the ticket so it carries its number and link; a person
      raising the category can make an incident match; updates are not posted; Test per rule. Checks: 4 more dev
      tests, the api suite with a stand-in Teams channel, the ui suite (category change, rule editor)

#### Further features for incidents (documented 25 Dec 2026, not built)
Asked for: "What other feature can be added? document it down all."

*Seeing and grouping*
- [ ] Grouped view: incidents of the same cause side by side (still one INC per message), with bulk resolve, bulk
      Envoy fix and bulk raise; a "major incident" parent when many fail at once (a partner down), children linked
- [ ] SLA breaches and at-risk SLAs as incidents (item 30); certificates about to expire (item 47, from Test connection)
- [ ] Related incidents: same root cause, same partner, same change; link or merge duplicates
- [ ] Customer rules: which kinds open incidents, severity per integration or partner, open only after N failures
      in M minutes, quiet hours

*Responding*
- [ ] Response targets per severity (time to acknowledge, time to resolve) with warnings and escalation
- [ ] Assignment rules and on-call: by integration, partner or kind to a team; round robin; hand-over notes
- [ ] Runbooks per cause or kind, written by the customer, shown as a checklist on the incident
- [ ] Maintenance windows: planned downtime opens no incidents; snooze an incident until a time
- [ ] Watchers and notifications: follow an incident; e-mail, Teams or Slack on each change; @mentions in notes
- [ ] Partner notification: tell the partner (e-mail or webhook) when their side causes the failures

*Fixing*
- [ ] More Envoy fixes: missing reference-table codes proposed as rows for approval; a renamed target field from a
      4xx reply; credentials guidance from Test connection; bulk fixes across a group
- [ ] Envoy summary of an incident in plain words, and the bank's own model for causes the rules don't recognise
- [ ] Link the change request that caused it (from impact and regression, items 25 and 28) and the one that fixed it

*Other tools*
- [ ] Two-way sync with Jira and ServiceNow: resolved or commented in the tool comes back (signed webhook)
- [ ] Teams: optional resolution card and threaded updates; Slack channels with the same rules
- [ ] PagerDuty and Opsgenie (paging), e-mail, BMC Helix / Remedy, Zendesk,
      Freshservice; field mapping per tool (priority, components, custom fields, CMDB configuration item)
- [ ] MCP tools for agents to read and triage incidents (never resolve without a person)

*Learning and evidence*
- [ ] Measures: time to acknowledge and resolve, incidents per integration, partner and kind over time, top recurring
      causes; monthly report
- [ ] Post-incident review document generated from the history (timeline, cause, actions) for sign-off
- [ ] Incidents in the evidence pack (item 37) and the audit pack; CSV export; incident retention
- [ ] Incident texts (why, fix, history) in the person's language (with item 57's server messages)
- [ ] Incidents per business unit with multi-tenancy (item 13)

### 59. A tidier Integrations screen ✅ (asked for, agreed and built 25 Dec 2026)
Asked for: "can we take some options out from the integrtion screen and keep it in the drodown under integration."
- [x] Integrations in the menu bar gets a ▾: New integration…, Partners from a template…, Change many integrations…,
      Draft with Envoy… (when Envoy is on), and the Playground (moved from the user menu). Clicking the word
      Integrations still opens the list; Map stays in Data maintenance, Approvals in Admin
- [x] Nothing left above the list of integrations (four buttons before)
- [x] The selected integration's toolbar: Tests, Test connection, Ask Envoy, More ▾ and Submit for approval (ten
      buttons before). More holds Mapping sheet, Audit pack, History, Test in Playground, Rule from words and, last
      and in red, Request deletion. More shows on the Configuration view only, as those actions did
- [x] The new labels in the six languages of item 57
- [x] Checks: the ui suite (menu items by permission, Playground and New integration from the menu, More's items
      and order, closes after a choice, hidden on other views); a timing gap in the incidents screen test closed

**Suggested order (to decide together):** the scan's strongest wedge for Parley is "integrations that fix
themselves and never lose a transaction": item 39's API watch, then 50 (reconciliation), then 51, all done 23 Dec 2026. The AI-readiness
wedge (55 and 52) can follow, building on the glossary and Envoy.

### Working agreement
- One item at a time, in the order we choose together.
- Each item ends with tests, a short demo and an update to this file.
- Each item also updates `docs/client/industry-problems.yaml` (status of the problems it solves) and rebuilds the client document.
- Each item also updates the design document (`docs/DESIGN.md`, kept in step with the Claude doc "Parley design
  document"): what the feature does, how to use and configure it, the expected outcome and what to check when it fails,
  plus the troubleshooting index, the settings appendix and the screen reference (a row for every new or changed
  menu, tab and button); committed with the feature.
- Each item also runs the use-case library (`python test-automation/run.py run`), moves the use cases it unlocks to "ready" and regenerates the client report (`python test-automation/run.py report`).
- Each item also adds its end-to-end check to the api suite (`test-automation/suites/api`, through the public API
  only) and, for a new screen, to the ui suite; GitHub Actions runs every suite on each push (`tests.yml`).
