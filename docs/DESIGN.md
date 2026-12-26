# Parley design document

Last updated 26 December 2026 · Ankit Singhai

The working copy is the Claude doc [Parley design document](https://claude.ai/artifact/Gwu7zqzH2bQgW3vb5NnNNa); this file is its version kept in Git. Each feature updates both (see the working agreement in `docs/ROADMAP.md`).

## About this document

Parley is integration middleware: it receives a message from one system, checks it, transforms it and delivers it to another, under maker-checker governance. This document describes every feature of release 1.1.0 (December 2026) for the people who install, configure, operate and audit it.

Each feature is described the same way:

- **What it does:** the opening sentence.
- **Use:** the screen or API and the steps.
- **Configure:** the settings or the integration’s YAML keys.
- **Expected:** what you see when it works.
- **If it fails:** what to check, in order.

Screens are named as they appear: Integrations ▾, Data maintenance, Operations, Admin › Settings. Every change to an integration goes through maker-checker: a maker proposes, a different person approves in Approvals. That rule is not repeated under each feature. Every setting named `UT_…` is an environment variable or a secret in the secrets manager; integrations name secrets, never hold them. All sample values in this document are fictional.

The repository holds the detail behind each section: `README.md` (feature reference and API), `deployment/` (installation routes and guides), `docs/ROADMAP.md` (what is built and what is planned) and `docs/LICENSING.md` (licences).

## Architecture overview

Every message passes the same five stages, and every Parley instance shares one database, so any number of instances can run side by side with no shared folder.

![A message passes five stages; every instance shares one database](images/architecture.png)

The stages are described in the sections that follow: receiving and delivering under Connectors, checking under Operations, reading and mapping under Mapping and Formats, routing and merging under Orchestration. Around them, the screens and API carry governance (maker-checker, approvals, specifications), operations (messages, incidents, dashboard) and administration. One instance at a time, chosen through a lease in the database, runs the background jobs: pollers, retries, alerts, SLA checks, incidents, retention and the nightly checks. Parley needs nothing on the internet; it reaches only the services the bank names.

## Installation, settings and licence

Parley installs four ways, all from `deployment/`, and every route needs a database, two keys and a licence file.

| Route | For | Where |
| --- | --- | --- |
| Kubernetes and OpenShift (Helm chart) | Several instances, high availability | `deployment/kubernetes` |
| Plain servers with systemd | RHEL 8–9, Ubuntu 22.04–24.04, no Kubernetes | `deployment/vm` |
| Docker Compose | One server, pilots | `deployment/docker` |
| Air-gapped bundle | No internet in the data centre | `deployment/offline` |

### Installing

- **Use:** follow the route’s README, then `deployment/docs/INSTALLATION_GUIDE.md`: prepare, install, check, go live.
- **Configure:** every setting is listed in `deployment/config/parley.env.example`. Required: `UT_DATABASE_URL` (PostgreSQL 13+, Oracle 19c+ or SQL Server 2019+), `UT_SECRET_KEY` and `UT_DATA_KEY` (32+ random characters each, kept outside the database), `UT_INITIAL_ADMIN_PASSWORD` and the licence file. `UT_DB_AUTO_UPGRADE=on` upgrades the database at start-up; `off` leaves it to the DBA (`deployment/database/sql/<database>/`).
- **Expected:** `/health` answers, the sign-in page loads, Admin › About shows the version, the database version and no key warning.
- **If it fails:** run `python -m app.dbmigrate status` (database reachable, at the right version); read the start-up log (it names a missing setting, a refused licence or a database newer than the release); check Admin › About for “data key kept in the database”; on Oracle check AL32UTF8; on SQL Server check a UTF-8, case-sensitive collation.

### Licence

Parley runs only with a valid licence file from Parley, checked on the server with no call outside the network.

- **Use:** put the file at `/etc/parley/parley-licence.json`, or the Kubernetes Secret `parley-licence`, or `deployment/config/parley-licence.json` for Compose. Renew in Admin › Licence › Upload licence, or replace the file and press Check again.
- **Configure:** `UT_LICENCE_FILE` (a path) or `UT_LICENCE` (the text, also from the secrets manager). The file states the customer, edition, environments, instances per environment, dates and grace days.
- **Expected:** Admin › Licence shows Active, the dates, the servers running Parley now, and any other licence file found with why it is not used. A banner appears on every screen 30 days before the end.
- **If it fails:** Parley refuses to start and logs the reason: missing, “changed after it was issued” (the file was edited), unknown key, not started, ended, or a development licence where `PARLEY_ENV=production`. While running, an ended licence stops message processing (503) and shows a stop page; an administrator uploads the renewal and processing resumes. More servers than licensed shows a warning, not a stop.

### Moving between environments

- **Use:** Format directory › Export / Import; Git integration (section on governance) for integrations. Promotion pipelines between dev, test, UAT and production are designed but not built (roadmap item 27).
- **If it fails:** an import arrives as pending additions that need approval; a tampered export is refused.

## Sign-in, users, roles and permissions

What a person can do comes only from their role’s permissions, and no one approves their own change.

### Sign-in and sessions

- **Use:** username and password on the sign-in page; the session cookie lasts 8 hours. Language is chosen per person under their name › Language.
- **Configure:** the first `admin` comes from `UT_INITIAL_ADMIN_PASSWORD` (if unset, a random password is printed in the log). New users get a temporary password and change it at first sign-in. `UT_ADMIN_TOKEN` gives automation an admin header that can propose but never approve.
- **Expected:** five failed attempts lock the account or address for 5 minutes; every sign-in is in the audit log.
- **If it fails:** a locked account unlocks after 5 minutes or an administrator resets the password in Users; “temporary password” means the person must change it first.

### Two-factor authentication

- **Use:** the person’s menu › Two-factor authentication: scan the QR code, enter the 6-digit code, keep the 10 recovery codes.
- **Configure:** require it for everyone in Users and roles, or `UT_REQUIRE_2FA=true`. Secrets are encrypted with `UT_SECRET_KEY`.
- **Expected:** sign-in asks for the code; the evidence pack lists users without 2FA as exceptions.
- **If it fails:** codes rejected usually means the phone’s clock is wrong; a lost phone uses a recovery code, or an administrator resets 2FA.

### Single sign-on (OpenID Connect)

- **Use:** “Sign in with …” on the sign-in page; roles come from directory groups on every sign-in.
- **Configure:** the issuer, client id, `UT_OIDC_CLIENT_SECRET` and the group-to-role map in the settings (Entra ID, AD FS, Okta, Keycloak, Ping). SAML is not supported.
- **Expected:** a person’s role follows their group; removing them from the group removes access at their next sign-in.
- **If it fails:** check the redirect address registered at the identity provider, that the token carries the groups claim, and the clock on both sides.

### Roles and permissions

| Role | Can |
| --- | --- |
| viewer | See messages, integrations, previews |
| operator | Viewer + resend messages, work on incidents |
| approver | Viewer + approve integration changes, work on incidents |
| analyst | Write specifications and format-directory entries |
| admin | Everything, including users, roles, settings, licence |

- **Use:** Admin › Roles: create custom roles from the permissions; Admin › Users: assign them.
- **Configure:** sensitive permissions are separate: `data.unmask` (see protected values, with a reason), `data.protect`, `business.view`, `assist.use` (Envoy), `agents.use` (MCP), `incidents.manage`, `formats.manage` / `formats.approve`.
- **Expected:** buttons a person can’t use are hidden; the API refuses them with 403.
- **If it fails:** “With a single admin you can’t change integrations”: create a second user with the approver role. A missing button means a missing permission; check the role in Admin › Roles.

## Integrations: creating and configuring

An integration is one YAML configuration: where messages come from, how they are checked and mapped, and where they go.

```yaml
id: orders-to-erp
name: Web orders to ERP
source: {format: json}
target: {format: xml}
inbound: {type: http}
outbound: {type: http, url: https://erp.example.internal/orders, auth: {type: bearer, token_env: ERP_TOKEN}}
mapping:
  fields:
    - {from: order.id, to: SalesOrder.Number, required: true}
    - {from: "order.lines[*].qty", to: "SalesOrder.Line[*].Quantity"}
retry: {max_attempts: 5, backoff_seconds: 60}
```

### Creating an integration

- **Use:** Integrations ▾ › New integration… and pick a start: from sample files (source and target examples; fields matched by name and meaning), from a mapping spreadsheet (one row per rule), from an accelerator (ready-made payment flows such as pain.001, pacs.008 and MT103), by importing a YAML file, or blank. Draft with Envoy… drafts one from two samples when Envoy is on.
- **Configure:** review the matches in the editor, add fixed values and rules, then Submit for approval.
- **Expected:** a change request in Approvals; once a different person approves, the integration is live and its endpoint answers.
- **If it fails:** the editor shows validation errors by line (unknown keys such as a misspelt `tranform:` are refused); an accelerator lists every field path missing from the format the organisation uploaded.

### Partner templates

- **Use:** mark a base integration `template: true`; each partner `extends:` it with its own `params` (used as `$params.name`) and overrides. Integrations ▾ › Partners from a template… onboards a whole CSV or Excel list.
- **Expected:** one change request per partner; a template change reaches every partner and is regression-tested on each.
- **If it fails:** the onboarding preview lists rows with missing ids or settings before anything is proposed.

### The integration screen

- **Use:** the toolbar keeps Tests, Test connection, Ask Envoy and Submit for approval; More ▾ holds Mapping sheet, Audit pack, History, Test in Playground, Rule from words and Request deletion. The view tabs are Configuration, Validation, Specification, Timings and Flow.
- **Expected:** History lists every approved version with maker and checker; the Mapping sheet downloads as Excel and can be imported again.

### Playground and Test connection

- **Use:** Integrations ▾ › Playground runs a sample through an integration without sending it. Test connection checks every connector and live lookup without sending or reading data.
- **Expected:** Playground shows the output; Test connection shows a line per check: secret found, address answers, database connects and table exists, folder readable, SFTP key matches, certificate subject and expiry.
- **If it fails:** each failed line names the cause (secret not found, connection refused, TLS certificate not trusted, table missing). Fix the secret or address and test again.

## Mapping, calculations, lookups and enrichment

A mapping is a list of rules, each writing one target field from source fields, fixed values, calculations or lookups; nothing else can run.

### Field rules and transforms

- **Use:** Configuration view, or the mapping spreadsheet.
- **Configure:** `mapping.fields` with `from`, `to`, `value`, `default`, `required`, `join`, `prepare`, `transform` (e.g. `upper`, `fixed:2`, `slice:0:3`, `regex:`, `max:35`, date formats), `lookup` (inline code map), `note`. `mode: passthrough` copies everything, then `rename` and `drop`. `[*]` maps repeating items; `[-1]` reads the last one.
- **Expected:** Playground shows the output; the specification lists each rule in plain words.
- **If it fails:** a missing source field leaves the target out (or uses `default`); `required: true` fails the message at stage `mapping` and “Where it stopped” shows the field, how its value was built and the error.

### Calculations

- **Configure:** `calc:` with fields as `{path}`, exact decimal arithmetic (0.1 + 0.2 = 0.3), `round`, `round_even`, `round_to(x, 0.05)`, `ceil`, `floor`, `sum`, `count`, `avg`, `min`, `max`, `sum_if`, `count_if`, `coalesce`, conditions, `hours_between`, `days_between`.
- **Expected:** totals, tax and FX conversions to the cent, with the market’s rounding rule.
- **If it fails:** a calculation that doesn’t compile is refused when proposed; a non-numeric input fails the message with the field named.

### Reference tables

- **Use:** Reference tables: upload CSV or Excel (FX rates, tax rates, code maps); a second person approves each version.
- **Configure:** `lookup_table: {table, column, on_missing: reject | default | keep | skip}`; `ref()` and `ref_at(table, column, date, key)` in calculations; `valid_from` / `valid_to` columns for dated rows.
- **Expected:** every mapping uses the new version at once; older versions stay for audit; the lineage records the table version used.
- **If it fails:** a key not in the table with `on_missing: reject` fails the message; “Why messages are failing” groups them (“codes st-branches doesn’t have yet: 999, 777”). Add the rows, approve, then resend the group.

### Live lookups

- **Configure:** `lookup_api: {url, token_env, result, timeout, cache_seconds, on_missing, on_error}` or `lookup_db: {dsn_env, query, on_missing}` (one read-only SELECT, `:key`).
- **Expected:** the message timeline shows an “enriched” line per source (calls, from cache, missing, time).
- **If it fails:** Test connection checks each lookup; `on_error` decides between failing the message and using a default. A slow lookup shows in Timings as “live lookups”.

## Formats, documents and character encodings

Parley reads and writes 16 formats; standards content (message definitions, code lists) always comes from the customer, never from Parley.

| Format | `format:` | Notes |
| --- | --- | --- |
| JSON, XML, CSV, YAML | `json`, `xml`, `csv`, `yaml` | XML namespaces and prefixes via `target.options.namespaces` |
| Fixed width, key=value, text | `fixed_width`, `key_value`, `txt` | Lengths in characters, bytes or display columns |
| SWIFT MT | `txt` `or swift_mt` | Generic tag:value syntax; field use from the customer’s guidelines |
| EDI | `x12`, `edifact`, `tradacoms` | Envelopes and control counts written automatically; loops declared |
| HL7 v2 | `hl7` | Components, repetitions, escape sequences |
| COBOL / EBCDIC | `cobol` | Copybooks: COMP-3, OCCURS, REDEFINES |
| Excel | `xlsx` | As a message, not only as a mapping sheet |
| PDF, Word, images | `pdf`, `docx`, `image` | Field and table rules; OCR for scans |

### Messages in structured formats

- **Configure:** `source.format`, `target.format` and their `options` (delimiter, header, loops, element names from data with `name_from`, a JSON list as the root with `unwrap`). XSLT is available for XML-to-XML when a mapping is not enough.
- **Expected:** the format catalogue (`test-automation/formats/`) holds a worked example per format.
- **If it fails:** a file that can’t be read fails at stage `read` with the line and position; check the delimiter, the loop declaration or the copybook against a sample in the Playground.

### PDF, Word and scanned documents

- **Configure:** field rules (after a label, same or next line, regex, type, required, page) and table rules (row pattern with named columns, start, stop). `ocr_language` for scans. `document_review.when: always | uncertain | never`. Optional `source.options.ai` asks a model the customer approves for fields the rules missed.
- **Expected:** documents with a missing field, an unread table line, OCR pages or AI values wait in Admin › Approvals › Documents; the reviewer sees the original beside the fields, corrects and approves.
- **If it fails:** table lines that don’t match are reported, not dropped; adjust the row pattern. OCR needs the language pack (named with its package when missing).

### Character encodings

- **Configure:** `source.options.encoding` (UTF-8, UTF-16, Windows-1252, ISO-8859-x, GB18030, Big5, or `auto`); `target.options.encoding` for output; `encoding_errors: replace` writes `?` instead of stopping.
- **Expected:** the sender’s `charset` header is honoured when the integration names none; output bytes and the content type agree.
- **If it fails:** an undecodable file fails with the byte position; a character the output encoding lacks stops the message with the character and line. Name the right encoding, or allow `replace`.

## Connectors: receiving and delivering

Each integration has one `inbound` and one `outbound` connector; credentials are always secret names, never values.

| Type | In | Out | Main settings |
| --- | --- | --- | --- |
| `http` | Ingest API | ✓ | `url`, `auth`: API key, basic, bearer, JWT, OAuth2; `tls` for client certificates |
| `http_poll` | Polled |  | `url`, `items`, `next` (e.g. `@odata.nextLink`), `since_param` |
| `database` | Polled | ✓ | `dsn_env`, `query`, `watermark`, `after_success`; `table`, `mode: insert / upsert`, `key` |
| `folder` | Polled | ✓ | `path` under `UT_FILE_ROOTS`, `pattern`, `archive`, `filename` |
| `sftp` | Polled | ✓ | `sftp_host`, `host_key` (required), `username_env`, `private_key_env` or `password_env`, `checksum_file` |
| `email` | Polled (IMAP) |  | `imap_host`, `allowed_senders` (required), `attachment_pattern` |
| `kafka`, `rabbitmq` | Worker | ✓ | Topic or queue |

### Receiving over HTTP

- **Use:** the sender posts to `/api/v1/ingest/<integration-id>` with its credentials.
- **Expected:** the reply is the transformed output (or 202 with a message id when the queue is on); the message appears in Messages with its timeline.
- **If it fails:** 401 or 403 means the sender’s token or key; 409 a duplicate; 422 failed input checks (the reply names the rule); 429 the queue is full (retry after the `Retry-After` header); 503 the licence has ended.

### Polled sources and schedules

- **Configure:** `every_seconds`, or `schedule: {at: ["18:00"], days: [mon, tue, wed, thu, fri], timezone: Asia/Singapore, catch_up_minutes: 120}`. Only one instance polls at a time.
- **Use:** `GET /api/v1/pollers` shows where each source has got to; Run now runs it at once.
- **Expected:** each run’s rows or files become messages; database watermarks and archived files stop the same record being sent twice.
- **If it fails:** the poller shows its last error and becomes a critical incident; run Test connection. A time missed while no instance ran is made up within `catch_up_minutes`, otherwise recorded as missed.

### Delivering

- **Configure:** `outbound`, plus `retry: {max_attempts, backoff_seconds, max_backoff_seconds}`.
- **Expected:** delivered status with the target’s response; files are written as hidden `.part` and renamed when complete; SFTP never overwrites.
- **If it fails:** failed deliveries retry with back-off, then go to the dead-letter queue (fatal incident). Check the target with Test connection, then Retry delivery now, or resend the group from “Why messages are failing”.

### Client certificates (mutual TLS)

- **Configure:** `tls: {client_cert_env, client_key_env, key_password_env, ca_env}` on `http`, `http_poll` or `lookup_api`; each a secret holding PEM text or a mounted file path.
- **Expected:** Test connection shows the certificate’s subject and expiry, with a warning inside 30 days.
- **If it fails:** “certificate and key aren’t a pair” or a missing secret is reported and not retried. Certificate checking can’t be switched off; a partner’s private CA goes in `ca_env`.

## Orchestration

Integrations can be chained: one message routed to many targets, many merged into one, steps run in dependency order, replies matched to originals, and delivered steps undone when a later one fails. Integration › Flow draws all of it for each integration and shows, for each message, which step it reached.

### Routing, splitting and filtering

- **Configure:** `routing: {split: "orders[*]", routes: [{to: shop-a, when: "{orders[0].channel} == 'a'"}, {to: wms}], mode: all | first, on_no_route: reject | ignore}`; `mapping.filter: [{items: customers, keep_if: "{optIn} == 'Y'"}]`.
- **Expected:** routed messages are linked to the original, keep its correlation id, and are delivered, retried and repaired on their own.
- **If it fails:** “no route” rejects the message unless `on_no_route: ignore`; loops stop after 5 levels. Use Flow › Run steps… on the message to see which condition did not match.

### Merging many messages into one

- **Configure:** `merge: {enabled: true, close: {every_minutes, at, max_messages, max_mb, idle_minutes}, items, group_by, fields, sort_by, header, on_empty}`.
- **Use:** Operations › Merge windows shows open windows; Close now closes one.
- **Expected:** each message is answered 202 with its window; when the window closes, one list or one summary row per group is delivered; inputs show `merged` with a link to the output.
- **If it fails:** a message that fails its checks never joins a window; repaired, it joins the window open then. Not combined with `routing` or `large_file`.

### Steps in dependency order

- **Configure:** `depends_on: [{integration: crm-accounts, key: "contacts[*].account_id", matches: "accounts[*].id", within_minutes: 1440, on_timeout: fail | release}]`.
- **Expected:** a message whose records are not yet delivered waits (status `waiting`, 202 to the caller) and is released in arrival order once nothing is missing.
- **If it fails:** `GET /api/v1/flows/waiting` and the message timeline name the missing keys and any failed message blocking them; repair that one. At the deadline it fails at stage `dependency`, or is released with `on_timeout: release`.

### Waiting for a reply

- **Configure:** `expect_reply: {key, within_minutes}` on the sending integration; `reply_for: {integration, key, status, accepted, rejected, on_unmatched}` on the receiving one (e.g. pain.002 answering pain.001).
- **Expected:** reply status `awaiting`, then `accepted`, `rejected`, `pending` or `received`; Messages filters by reply status.
- **If it fails:** no reply by the deadline sets `overdue` (alert rule `reply_overdue`); a reply matching nothing is kept as `unmatched`. Check that both key paths point at the same value.

### Undo when a later step fails

- **Configure:** `compensate: {integration: erp-order-cancel, when: route_failed | manual}` on the route to undo.
- **Expected:** when another route of the same message fails for good, the delivered output goes through the named integration (e.g. a cancellation), linked to the original; at most once per message. With `manual`, an operator uses message › Undo….
- **If it fails:** the cancellation is an ordinary message: repair and resend it like any other.

## Governance

Nothing goes live until a second person approves it, after seeing its difference, its impact and its result on real recent messages.

### Maker-checker and Approvals

- **Use:** Submit for approval opens a dialog with the impact and an optional test on recent messages; the checker reviews in Admin › Approvals › Config changes and approves or rejects with a reason. The maker can withdraw.
- **Expected:** approval puts it live at once; History records maker, checker and time. One pending change per integration.
- **If it fails:** “conflict” means the live configuration changed after the proposal: propose again. The automation token and the maker can never approve.

### Impact analysis

- **Use:** shown in the submit dialog and to the approver; Map › “Where is a field used?” answers for any field.
- **Expected:** fields removed, renamed, added; what breaks (routes, partners of a template, output schema, masked fields); signed specifications that need re-signing; a risk level high, check or low.

### Regression testing

- **Use:** automatic on every submitted change; Quality › Regression tests lists every run; Run regression… tests chosen pending changes. Saved test cases per integration (message › Save as test case) must keep their output.
- **Configure:** Admin › Settings › Regression testing: don’t show, show, or differences must be confirmed by the approver; `regression.ignore` for paths that change every run.
- **Expected:** “Tested on 500 messages: 498 same, 2 different values”, each difference with field, before and after; verdict safe, check or breaking.
- **If it fails:** “no recent messages” means nothing to compare: add test cases. Values such as `now` or generated ids are left out automatically; add others to `regression.ignore`.

### Specifications and sign-off

- **Use:** Integration › Specification: generated from the configuration (interfaces, formats, every rule in plain words, error handling, an example); add purpose, owners and volumes; choose reviewers. Download as PDF or Word.
- **Configure:** Admin › Settings can require a signed specification matching the proposed configuration (by fingerprint) before approval. `specs.edit` lets analysts write without changing configurations.
- **Expected:** a signed version is locked; the integration shows “Running: v3, signed 10 Dec by …”.
- **If it fails:** a warning badge means the running configuration has no matching signed specification: write a new version and send it for sign-off.

### Change many integrations

- **Use:** Integrations ▾ › Change many integrations…: rename a field, replace text (a base address) or rename a secret everywhere it appears.
- **Expected:** a preview with each integration’s changed lines and risk; one change request per integration, linked as a set, approved or rejected at once.

### Git integration

- **Use:** Admin › Settings › Git integration (GitHub, GitLab, Azure DevOps, Bitbucket); Export to repository…; Sync status.
- **Configure:** provider, address, repository, branch, folder, and the access token and webhook secret by name. The provider calls `POST /api/v1/git/webhook`.
- **Expected:** a Parley edit opens a pull request `parley/change-<n>`; a pull request made in Git becomes a Parley change; Parley posts the impact and tests as status check `parley/checks`; a merge approved by a reviewer matched by e-mail goes live.
- **If it fails:** Test connection in the settings; an unsigned webhook is refused; a reviewer not matched by e-mail leaves the change for a Parley checker (Bitbucket Cloud always). Check again on a pull request reads it again after a missed call.

## Operations

Operators see every message with its timeline, why failures happen, and the actions to fix them, from one dashboard.

### Dashboard

- **Use:** volume, success rate, failures, retries, dead letters and response times per integration and partner; a calendar of each day’s passed and failed counts; Pending work (what needs you, what you wait on); “Why messages are failing” groups failures by cause with a suggested fix and actions.
- **Expected:** clicking a slice, a day or a group opens those messages.

### Messages, repair and resend

- **Use:** Messages lists and filters by integration, status, partner, reply status and date. A message shows its payloads, timeline, Where it stopped, lineage and flow steps. Resend the original or an edited payload; select many and resend in bulk.
- **Configure:** four-eyes repair (per integration or for all): an edited message needs a second person’s approval before it is resent.
- **Expected:** a resend is linked to the original; repairs keep before and after.
- **If it fails:** “Where it stopped” names the stage (input checks, read, mapping, write, output checks, routing, delivery). Fix the cause first (reference table, connection, configuration), then resend.

### Retries and dead letters

- **Configure:** `retry: {max_attempts: 5, backoff_seconds: 60, max_backoff_seconds: 3600}`.
- **Expected:** a failed delivery retries with back-off, then becomes dead (fatal incident); Retry delivery now sends it again.

### Input checks and duplicates

- **Use:** integration › Validation, without editing YAML.
- **Configure:** `validation: {mode: reject | warn, input_schema, output_schema, rules}` with checks such as `required`, `positive`, `in`, `regex`, `max_length`, `iso_currency`, `iban`, `bic`, `ifsc`, `date`; `duplicates: {fields, window_minutes, action: reject | warn, fuzzy}`.
- **Expected:** a failing check returns 422 naming the rule; a duplicate returns 409.
- **If it fails:** a schema that won’t load is refused when proposed; schemas never fetch anything over the network.

### Queue for peaks

- **Configure:** `queue: {enabled: true, priority: 1–9, rate_per_second, order_by, max_depth}`; `UT_QUEUE_WORKERS` (4 per process), `UT_QUEUE_MAX_DEPTH` (100,000).
- **Expected:** the caller gets 202 at once; `GET /api/v1/queue` shows what waits and for how long.
- **If it fails:** 429 with `Retry-After` when full; a stopped instance’s messages are taken over after `UT_QUEUE_LEASE_SECONDS`.

### Very large files

- **Configure:** `large_file: {enabled: true, chunk_records, on_bad_record, max_bad_percent, deliver, control_totals, done_marker, require_checksum}`; `UT_LARGE_FILE_STORE` for storage.
- **Use:** Operations › Large files: progress, time left, counts, control totals, Resume, Cancel, error report, download.
- **Expected:** memory stays flat; counts and control totals reconciled before delivery.
- **If it fails:** bad records go to the error report (line and reason, never content); above the limit the file stops. A partly delivered file resumes from the first undelivered chunk.

### Alerts, SLAs and business figures

- **Configure:** Admin › Settings › Alerts: e-mail (`UT_SMTP_*`), Teams, Slack or a webhook; kinds include failure spikes, stuck queues, `sla`, `compliance`, `schema_drift`, `reply_overdue`, `reconciliation`, `health_report`. `sla: {deliver_within_minutes, warn_percent, arrivals}` per integration. `metrics:` per integration for business values; reporting currency and FX table in Settings.
- **Expected:** SLAs green, amber, red on the dashboard; business row (value, counts by kind) for people with `business.view`.
- **If it fails:** no e-mail means check the SMTP relay settings and that the rule’s threshold was reached; a currency with no rate is shown, never guessed.

### Timings and Run steps

- **Use:** integration › Timings shows time per stage per day against the period before; Flow › Run steps… runs one message step by step without delivering.
- **Expected:** “Slower by 95% than the period before, mostly partner response”; each step done, failed, skipped or not run, with values.

## Incidents, Jira, ServiceNow, webhook and Teams

Every problem Parley finds becomes a numbered incident (INC000001) that says where it happened, why and the likely fix, and closes itself when the problem goes away.

| Category | Raised for |
| --- | --- |
| Fatal | A message dead after its retries; a missing secret |
| Critical | A target or source not answering; a mapped field stopped arriving; a high-risk partner API change; a configuration changed outside approval; a failing background job |
| Major | Other failed messages; reconciliation differences |
| Minor | A new unmapped field; no signed specification |

### The Incidents screen

- **Use:** Incidents in the menu: filter by status, kind, category, integration; open one for its link (one click to the message, integration, drift finding or setting), cause, fix and history. People with `incidents.manage` assign, add notes, change the category, resolve and reopen.
- **Expected:** one incident per failed message; a resend that fails again joins the same one; a message resent and delivered resolves it. Links: `https://<parley>/#incident/INC000123`.
- **If it fails:** no incidents appearing means the background jobs are not running: check `GET /api/v1/jobs` (a leader holds the lease) and the licence.

### Fix with Envoy

- **Use:** on an incident, when Envoy is on: Envoy checks first (e.g. Test connection) and proposes one action: a spelling saved as a fix rule and the message resent, a resend once the target answers, a mapping fix as a change request, a poller run.
- **Expected:** the action runs with the person’s own permissions after they confirm; Envoy never approves.

### Raising in Jira, ServiceNow or a webhook

- **Use:** Admin › Settings › Incidents: Parley only, or also in Jira (Cloud or Data Center), ServiceNow or a signed webhook; automatically from a chosen category, or by a person (Raise in … on the incident).
- **Configure:** the tool’s address, project or table, and credentials by secret name; the Parley address for links back. Test sends a sample.
- **Expected:** a ticket per incident, updated as it changes and resolved with it; the ticket number shows on the incident. No payloads leave Parley; a failed message’s error goes with values, bracketed text and non-Latin words removed.
- **If it fails:** the incident’s history shows each attempt; sending retries with back-off up to 8 times. Check the secret, the project key or table, and that the account may create issues.

### Microsoft Teams

- **Use:** Admin › Settings › Incidents › Teams rules (up to 20): category, kind, integration (`payments-*`) and partner.
- **Configure:** in Teams, a Workflows flow “Post to a channel when a webhook request is received”; keep its address as a secret and name it in the rule. Test posts a sample card.
- **Expected:** one card per new matching incident, with the ticket number when one was raised.
- **If it fails:** no card means no rule matched, or the secret is missing or wrong; Test shows the response from Teams.

## Quality checks

Parley checks itself every night and on demand: what runs against what was approved, what partners send against what they used to send, and one system’s records against another’s.

### Continuous compliance

- **Use:** Data maintenance › Quality checks › Compliance; Run check now. Adopt as baseline… for integrations running before maker-checker.
- **Configure:** time and time zone of the nightly check (default 02:00 Asia/Singapore); alert rules of kind `compliance`.
- **Expected:** each integration compliant, no signed spec, or not as approved (with the differing lines); new drift marked “new”.
- **If it fails:** “not as approved” means a configuration changed outside maker-checker: propose the running one through approval, or restore the approved version.

### Schema drift

- **Use:** Quality checks › Schema drift: Propose fix turns a suggestion into a change request; Dismiss as expected with a reason.
- **Expected:** “customerName stopped arriving; fullName is new, 75% match”, with the other integrations reading the same field. Needs 10 messages in each period (last 7 days against the 30 before).
- **If it fails:** no findings with little traffic is normal; findings resolve themselves when the shape returns.

### Partner API watch

- **Configure:** `api_definition: {url, operation: "POST /orders", secret}` (OpenAPI 2.0 or 3.x, or WSDL); upload the file instead when there is no internet.
- **Expected:** a finding for each change before any message fails, high risk when it hits what Parley sends; Accept new definition resets the baseline.
- **If it fails:** a definition that can’t be fetched is reported on the finding; Parley never follows a `$ref` outside the file.

### Health report

- **Use:** Quality checks › Health report for 30, 60 or 90 days; download as CSV; sent on the 1st of each month to alert rules of kind `health_report`.
- **Expected:** integrations with no traffic, idle connectors, unused reference tables, old format versions, near-duplicate mappings, configurations without a signed spec, each with what to do.

### Reconciliation and two-way sync

- **Use:** Operations › Reconciliation: define two sides (read-only database query, API, Parley’s own messages, or an uploaded file), the key and fields; run on demand or on a schedule.
- **Configure:** per field `compare: number | date | text`, `tolerance`, and who wins: `left`, `right`, `newest`, `ask`, `report`; `resync` sends fixes through an integration. `echo_of` on a return integration stops changes bouncing back.
- **Expected:** records only in one system and records that differ; fixes sent as linked messages after confirmation; echoes kept with status `echo`.
- **If it fails:** everything “only in one” usually means the keys don’t match (format, leading zeros, case): check the key paths and `ignore_case`.

### Replay and system migration

- **Use:** Data maintenance › Replays › New replay…: source system, date range, target integrations, batch size, rate; Check first maps without sending; Start replay… runs in the background with pause, resume, cancel.
- **Expected:** each replayed message linked to its original (channel `replay`); never sent twice to the same target.
- **If it fails:** Check first groups failures by cause before anything is sent; messages whose input was removed by retention are counted and skipped.

### Test cases and test data

- **Use:** message › Save as test case; integration › Tests. Format directory › Test data… generates up to 1,000 valid and 1,000 invalid messages (each breaking one named rule) from a directory entry or a schema.
- **Expected:** a ZIP with `valid/`, `invalid/` and `manifest.csv`, or a trial on an integration listing valid messages it failed and invalid ones it accepted.

## Data protection, secrets, retention, audit and evidence

Sensitive values are encrypted in every stored copy, secrets live outside Parley, and every security and configuration event is in a log nobody can rewrite.

### Protected fields (masking and field-level encryption)

- **Use:** Data maintenance › Protected fields: choose a field and where it applies (all, chosen integrations, one message), optionally also messages already stored. On a message, select a value › Protect this field.
- **Configure:** `protect_fields: [account, nric, passport]`, `protect_show: last4 | first2last4 | none`; `UT_DATA_KEY` (32 random bytes, base64), `UT_DATA_KEY_ID`, `UT_DATA_KEYS_OLD` for rotation; `POST /api/v1/protection/rekey` moves stored values to the new key.
- **Expected:** values shown as `XXXX-XXXX-9012` everywhere; resend, retries and repairs use the real values. “Show protected values” needs `data.unmask` and a reason, and is audited.
- **If it fails:** Admin › About warns when no `UT_DATA_KEY` is set (a fallback key in the database). Values under a key no longer configured can’t be read: keep old keys in `UT_DATA_KEYS_OLD` until `GET /api/v1/protection/keys` says they are unused.

### Secrets managers

- **Configure:** configurations name secrets (`password_env: CORE_DB_PASSWORD`); Parley looks in the environment, then the managers in `UT_SECRETS_PROVIDERS`: HashiCorp Vault (`VAULT_ADDR`, token, AppRole or Kubernetes sign-in), AWS Secrets Manager, Azure Key Vault. Cached `UT_SECRETS_TTL` seconds (300).
- **Use:** Admin › Settings › Secrets shows where each needed name was found and which integrations use it, never the value; Check again after rotating.
- **If it fails:** a missing secret is a fatal incident naming it; an unreachable manager uses the last value. Platform secrets read at start-up need a restart after rotation.

### Retention

- **Configure:** per integration or as a default: delete payloads after N days and keep the record; delete whole messages after M days (resolved incidents go with them).
- **Expected:** the nightly job deletes; messages still in progress are left alone.

### Audit log

- **Use:** Admin › Audit: search, Verify chain, export CSV or JSONL.
- **Expected:** every sign-in, change, approval, unmask and licence upload, hash-chained.
- **If it fails:** Verify chain shows where the chain breaks, meaning a row was changed outside Parley.

### Audit pack and evidence pack

- **Use:** integration › More › Audit pack (spec, approvals, versions, sign-offs, lineage). Admin › Audit › Evidence pack: one ZIP for a period and scope, laid out for MAS TRM, RBI, ISO/IEC 27001:2022 or internal audit; Check a pack verifies one.
- **Expected:** a cover report by control area with the exceptions found (configs not matching a signed spec, own approvals, users without 2FA, missing secrets, a broken audit chain); a signed manifest.
- **If it fails:** Check a pack says which file changed since the pack was made.

## Format directory and gap analysis

The format directory is the organisation’s own offline library of the standards it holds licences for; Parley ships it empty and never downloads standards content.

### Adding and maintaining formats

- **Use:** Format directory › Add a format: upload an XSD, a JSON Schema, a sample message, or a spreadsheet in Parley’s template (`Path, Type, Mandatory, Multiplicity, Max length, Codes, Pattern, Description`; ISO names such as `Max35Text` understood). Upload a new version label for the same message type; retire and restore versions.
- **Configure:** `formats.manage` proposes, `formats.approve` approves (analysts and approvers by default). Link an integration with `directory: {source | target: <family>}`.
- **Expected:** each entry lists every field with path, type, length, mandatory flag, codes and description. A new version shows what changed and which integrations it puts at risk.
- **If it fails:** an XSD with imports that aren’t uploaded can’t be read (nothing is fetched over the network): upload the imported files too.

### Compare and gap report

- **Use:** Compare: upload your own format (sample, schema, template or mapping sheet) and pick a directory format. Ask Envoy suggests sources for the gaps when Envoy is on.
- **Expected:** matched fields with the reason, mandatory fields with no source, your fields with no place, type, length, code-list and pattern conflicts with suggested fixes. Download as PDF or Word.

### From gap report to integration

- **Use:** Create integration from the comparison.
- **Expected:** a draft integration for approval, with the directory schema attached as output validation, and a specification holding the gap analysis and open points, ready for sign-off.

### Export and import between environments

- **Use:** Export the directory in test; Import it in production.
- **Expected:** imports arrive as pending additions needing approval again.
- **If it fails:** a file changed after export is refused.

## Reference data, matching, glossary, lineage and dependency map

These features answer where data comes from, where it goes, what it means, and which records are the same thing in different systems.

### Record matching and master data

- **Use:** Matching: upload two lists (CSV, Excel, JSON), choose fields, weights and methods (text, exact, e-mail, phone, date), the automatic and review thresholds.
- **Expected:** matched pairs, a review queue for uncertain ones, golden records with merge rules per column (left, right, longest, newest), and a proposed cross-reference table (`system, system_id → golden_id`). `fuzzy_ref()` uses it in mappings; `duplicates.fuzzy` catches near-duplicate messages.
- **If it fails:** too many in review: raise the weight of a reliable field or lower the review threshold; very large lists need blocking on a field.

### Business glossary

- **Use:** Data maintenance › Business glossary: a term, its definition, owner and the field names it covers; Fields without a term; CSV import and export. Definition conflicts lists terms computed in more than one way; Find an entity follows one id across systems.
- **Expected:** terms appear in specifications, lineage and where-used; a data owner agrees one definition or accepts a difference with a reason.

### Data lineage

- **Use:** Map › integration › Field lineage; message › Lineage; trace a field across routers to the source and target systems.
- **Expected:** each output field’s source fields and steps; for a message, the actual values at each step, the reference-table version and key used, calculation inputs and result. Masked fields stay masked.
- **If it fails:** a message with no lineage was processed before payloads were deleted by retention.

### Dependency map and impact of an outage

- **Use:** Map: systems, integrations, routes, templates and reference tables drawn from the running configurations. Click a system for what breaks if it goes down; click an integration for what feeds it and what it feeds.
- **Configure:** `inbound.system` and `outbound.system` name the systems; otherwise they are derived from the address.
- **Expected:** “what breaks if SAP goes down?” answered in one click, with the recent messages that reached each system.
- **If it fails:** the same system shown twice means two addresses for it: set `system:` on both integrations.

## Every language

Parley reads, checks, maps, matches, stores and delivers French, Thai, Greek, Arabic and Chinese text without losing a character, and stops rather than guesses when a target can’t carry it.

### Reading and writing text

- **Configure:** encodings as in the formats section; fixed-width `length_unit: characters | bytes | display`; `max:35:bytes:gbk` cuts by bytes; number transforms read Arabic-Indic, Thai and full-width digits and the separators `1 234,56` and `١٬٢٥٠٫٥٠`; dates read month names in five languages and Thai Buddhist years (`%BY`); `@fr`, `@th`, `@el`, `@ar`, `@zh` write month names.
- **Expected:** text is normalised to one Unicode form (é typed two ways is the same text); cutting never separates a letter from its Thai or Arabic marks.
- **If it fails:** a field one character short in a fixed-width file usually means lengths are counted in bytes: set `length_unit`. Switch normalisation off with `source.options.normalize: none` if a target needs the bytes exactly as received.

### Restricted character sets and fix rules

- **Configure:** SWIFT MT output is checked against SWIFT X; other targets set `target.options.charset` (`swift_x`, `swift_z`, `cbpr`, `edifact_unoa`, `edifact_unob`, `edifact_unoc`, `latin1`, `ascii`, `custom`, `none`).
- **Use:** a stopped message (stage `charset`) shows Fix characters… with a suggested Latin spelling (pinyin, Greek ELOT 743, Thai RTGS, Arabic names); confirm or edit it, for this integration or all.
- **Expected:** the spelling is saved as a fix rule (encrypted, audited) and applied next time, recorded on the message. Operations › Fix rules lists, changes, switches off or deletes them.
- **If it fails:** the same name stopping again means the rule was saved for another integration, or switched off: check Fix rules.

### Matching across scripts

- **Configure:** `across_scripts: true` on a match field, `duplicates.fuzzy_across_scripts`.
- **Expected:** 张伟 matches Zhang Wei; Greek accents, Arabic letter forms and Traditional and Simplified Chinese compare as the same.

### Documents and screens

- **Expected:** generated PDFs embed Noto fonts for every script, Arabic shaped right to left; OCR reads scans with `ocr_language`. Screens come in English, French, Thai, Greek, Arabic (right to left), Simplified and Traditional Chinese, chosen per person.
- **Known limits:** about 200 long help paragraphs and server messages are still in English; translations await native-speaker review.

## Envoy and AI agents (MCP)

Envoy is an optional assistant, off by default, that drafts and explains but never approves; AI agents reach Parley through MCP with the permissions of the person who created their token.

### Switching Envoy on

- **Use:** Admin › Settings › Envoy (administrators only): name it, choose the engine, then give `assist.use` to the roles that may use it.
- **Configure:** the built-in engine (no model, no network, always available), or the bank’s own OpenAI-compatible model server (Ollama, vLLM, llama.cpp, LM Studio): address, model, API key by secret name. Public addresses are refused unless allowed; only field names are sent unless samples are allowed. Offline installation: `docs/ENVOY.md`.
- **Expected:** Envoy is switched on only if the connection test passes.
- **If it fails:** the test names the problem (address unreachable, model not found, key refused); when the model is unreachable later, Envoy falls back to the built-in engine.

### What Envoy does

- **Use:** the Envoy panel on every screen and the Envoy buttons: draft a mapping from two samples, write a rule from plain words with a preview, suggest sources for gaps in a gap report, find messages, explain a failure, resend failed messages, run a poller, say what breaks if a system goes down, check whether a change is safe, fix an incident.
- **Expected:** every suggestion carries a confidence and a reason; changes appear as a card and run only after Confirm, through the normal API, with the person’s own permissions. Every use is in the audit log.
- **If it fails:** “Envoy is off” or a missing panel means Envoy is not switched on, or the role lacks `assist.use`.

### AI agents through MCP

- **Use:** Admin › Settings › AI agents switches the MCP server on at `POST /mcp`; a person with `agents.use` creates an agent token (user menu › Agent tokens): read only, or read and propose, up to 90 days, shown once.
- **Expected:** 14 tools for integrations, flows, messages (masked), lineage, glossary, failures and what breaks; with a proposing token, `run_steps` and `propose_change` (an ordinary change request someone else approves). Every call is audited with the token’s name.
- **If it fails:** 401 means the token expired or was revoked; a refused tool means the person lacks that permission. Agents never approve, resend, delete, manage users or see protected values in full.

## Scale, monitoring and deployment

Any number of instances share one database and no folder; background jobs run once across them; monitoring plugs into the organisation’s own tools and sends nothing out unless pointed somewhere.

### Several instances

- **Configure:** `UT_CONFIG_STORE=database` (default): approved configurations and XSLT files live in the database, each instance keeps a copy and picks up changes within `UT_CONFIG_REFRESH_SECONDS` (2).
- **Expected:** a change approved on one instance runs on all within seconds; the `integrations/` folder is only a seed.
- **If it fails:** an instance on an old configuration usually can’t reach the database; check its log.

### Background jobs

- **Expected:** retention, retries, alerts, SLA checks, pollers, incidents and the nightly checks run in one process, chosen through a lease in the database; another takes over within `UT_JOBS_LEASE_SECONDS` (30).
- **Use:** `GET /api/v1/jobs` shows the leader and each job’s last run, result and process.
- **If it fails:** no leader (metric `parley_jobs_lease_held` = 0) means no instance can write the lease: check the database. Jobs also pause when the licence has ended.

### Metrics, logs and traces

- **Configure:** `UT_METRICS=on` serves `/metrics` for Prometheus (with `UT_METRICS_TOKEN`); `UT_LOG_FORMAT=json` for Splunk, Elastic or Loki; `OTEL_EXPORTER_OTLP_ENDPOINT` for OpenTelemetry traces that continue the caller’s `traceparent`.
- **Expected:** `parley_messages_total`, `parley_message_seconds`, `parley_stage_seconds`, `parley_messages_open`, `parley_job_last_success_timestamp_seconds`, `parley_database_up`; one trace from the sending system through Parley to the target.
- **If it fails:** an empty `/metrics` means `UT_METRICS` is off; 401 means Prometheus doesn’t send the token.

### Database upgrades and backups

- **Use:** `python -m app.dbmigrate status | upgrade | sql | history`; the DBA’s SQL in `deployment/database/sql/` for PostgreSQL, Oracle and SQL Server.
- **Expected:** upgrades never recreate data; a database newer than the release is refused; the baseline can’t be downgraded (restore the backup instead). Backup covers the database, `UT_SECRET_KEY`, `UT_DATA_KEY`, the data volume and the settings (`deployment/docs/BACKUP_AND_RESTORE.md`).
- **If it fails:** with `UT_DB_AUTO_UPGRADE=off`, Parley refuses to start until the database is upgraded; run the upgrade or the DBA’s SQL.

## Troubleshooting index

Start from what you see; each row gives the checks in order and where the full description is.

| What you see | Check, in order | Section |
| --- | --- | --- |
| Parley won’t start | Start-up log; licence file (missing, changed, ended, development key in production); `UT_DATABASE_URL`; `python -m app.dbmigrate status` | Installation |
| All screens show “Parley has stopped” | Admin › Licence; upload the renewal or replace the file and Check again | Installation |
| Sender gets 401 or 403 | Sender’s token, key or certificate; the integration’s `auth` | Connectors |
| Sender gets 409 | Duplicate within the window; `duplicates` settings | Operations |
| Sender gets 422 | The input check named in the reply; the schema or rule | Operations |
| Sender gets 429 | Queue full; `max_depth`, workers, target speed | Operations |
| Message failed at `mapping` | Where it stopped: the field and its steps; `required`, calculation inputs | Mapping |
| Failed with “code not in table” | Reference table rows; approve, then resend the group | Mapping |
| Failed at `delivery` | Test connection; target status; secrets; certificate expiry | Connectors |
| Failed at `charset` | Fix characters…; Operations › Fix rules | Every language |
| Message `waiting` | `GET /api/v1/flows/waiting`; the blocking message | Orchestration |
| Reply `overdue` | Both key paths; the partner’s status message arrived? | Orchestration |
| Poller shows an error | Test connection; secret; watermark; schedule and catch-up | Connectors |
| No incidents, alerts or nightly checks | `GET /api/v1/jobs` (a leader?); licence; database | Scale |
| No ticket in Jira or ServiceNow | Incident history; secret; project or table; Test | Incidents |
| No Teams card | Rule filters; secret; Test | Incidents |
| Approve button refused | Own change; conflict (live changed); signed spec required; regression differences to confirm | Governance |
| Git pull request not checked | Webhook secret and address; Check again | Governance |
| Compliance “not as approved” | Changed outside maker-checker; propose or restore | Quality |
| Reconciliation: everything “only in one” | Key paths, formats, `ignore_case` | Quality |
| Protected values unreadable | `UT_DATA_KEYS_OLD` still holds the old key | Data protection |
| “Secret not found” | Admin › Settings › Secrets; provider order; Check again | Data protection |
| Audit chain broken | Verify chain shows the row; a database change outside Parley | Data protection |
| Envoy missing or off | Settings › Envoy; `assist.use`; model test | Envoy |
| Instance on an old configuration | Database reachable from it; its log | Scale |

For anything not listed, open the message or integration in question: its timeline, Where it stopped, Flow and Timings show what happened at each stage, and the audit log shows who changed what.

## Appendix: main settings and API

The full list of settings is `deployment/config/parley.env.example`; the full API table is at the end of `README.md`.

| Setting | Purpose | Default |
| --- | --- | --- |
| `UT_DATABASE_URL` | PostgreSQL, Oracle or SQL Server address | required |
| `UT_SECRET_KEY` | Sessions, 2FA secrets, signatures | required |
| `UT_DATA_KEY`, `UT_DATA_KEY_ID`, `UT_DATA_KEYS_OLD` | Field encryption and rotation | fallback key, with a warning |
| `UT_LICENCE_FILE`, `UT_LICENCE` | The licence | `/etc/parley/parley-licence.json` |
| `UT_INITIAL_ADMIN_PASSWORD` | First admin | random, printed in the log |
| `UT_DB_AUTO_UPGRADE` | Upgrade the database at start-up | on |
| `UT_SECRETS_PROVIDERS`, `UT_SECRETS_TTL` | Secrets managers and cache | environment only, 300 s |
| `UT_CONFIG_STORE`, `UT_CONFIG_REFRESH_SECONDS` | Where configurations live | database, 2 s |
| `UT_JOBS_LEASE_SECONDS` | Background-job leader takeover | 30 s |
| `UT_QUEUE_WORKERS`, `UT_QUEUE_MAX_DEPTH`, `UT_QUEUE_LEASE_SECONDS` | Queue | 4, 100,000, 300 s |
| `UT_LARGE_FILE_STORE` | Large-file storage (disk or S3-compatible) | data volume |
| `UT_FILE_ROOTS` | Folders connectors may use | none |
| `UT_SMTP_HOST`, `UT_SMTP_PORT`, `UT_SMTP_USER`, `UT_SMTP_PASSWORD`, `UT_SMTP_FROM` | E-mail alerts | none |
| `UT_REQUIRE_2FA` | 2FA for everyone | false |
| `UT_METRICS`, `UT_METRICS_TOKEN` | Prometheus | off |
| `UT_LOG_FORMAT` | `json` logs | text |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | OpenTelemetry traces | off |
| `PARLEY_ENV` | `production` refuses development licences and SQLite | none |

| API | Purpose |
| --- | --- |
| `POST /api/v1/ingest/{integration}` | Send a message |
| `GET /api/v1/messages`, `/messages/{id}`, `/messages/{id}/lineage` | Messages, timeline, lineage |
| `POST /api/v1/integrations/{id}/test-connection`, `/run-steps` | Test connection, Run steps |
| `GET /api/v1/integrations/{id}/flow` | Flow |
| `GET /api/v1/pollers`, `POST /api/v1/pollers/{id}/run` | Polled sources |
| `GET /api/v1/queue`, `/jobs`, `/flows/waiting` | Queue, background jobs, waiting messages |
| `GET /api/v1/incidents`, `/summary`, `/{INC}` | Incidents |
| `GET /api/v1/failures/clusters` | Why messages are failing |
| `GET /api/v1/compliance`, `POST /api/v1/compliance/run` | Compliance check |
| `GET /api/v1/dependencies`, `/dependencies/impact` | Dependency map, what breaks |
| `POST /api/v1/evidence/pack`, `/evidence/verify` | Evidence pack |
| `POST /api/v1/protection/rekey`, `GET /api/v1/protection/keys` | Key rotation |
| `GET /api/v1/licence`, `PUT /api/v1/licence` | Licence |
| `POST /api/v1/git/webhook` | Git provider calls |
| `POST /mcp` | AI agents |
