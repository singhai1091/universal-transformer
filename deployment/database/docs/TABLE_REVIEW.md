# Table review (22 December 2026)

Every Parley table was reviewed: is it needed, does it overlap with another, are its columns used, and does it
have the indexes its queries need. The changes are made by database upgrade **0010**
(`migrations/versions/0010_table_review.py`), for PostgreSQL, Oracle and SQLite. Existing data is copied across,
and the upgrade can be reversed.

**Result:** 41 tables became 38. Four tables were merged into others and one new table replaces two. One unused
column was dropped and three indexes were changed. On Oracle, three tables could not take any rows and are fixed.
The review also found gaps in the retention job, which are fixed in the code.

## 1. What changed

| Table | Change | Why |
|---|---|---|
| `awaited_replies` | **Removed**; merged into `messages` (new columns `reply_key`, `reply_due_at`) | Added for "waiting for a reply" (item 18). The reply status and the link to the reply were already on the message, so the table held a second copy. An original waiting for a reply is now found by the new index (`integration_id`, `reply_key`). The open/closed flag follows from the reply status. |
| `flow_waits` | **Removed**; merged into `queue_items` (status `waiting`, new columns `needs`, `due_at`) | Added for "steps in dependency order" (item 18). It held the same thing as `queue_items`: a message accepted now and processed later, payload encrypted with the data key. Now there is one place for held payloads and one way to encrypt them. Queue depth, back-pressure and the queue metrics leave the waiting rows out. |
| `poller_state` | **Removed**; becomes `integration_state` | One row per integration of runtime state: where its pick-up has got to and who is polling it now. |
| `queue_rates` | **Removed**; merged into `integration_state` (column `next_slot`) | Also one row per integration of runtime state (the rate-limit slot). Two tables keyed by integration with no reason to be apart. |
| `integration_state` | **New** (replaces the two above) | Runtime state per integration, shared by every instance. |
| `messages` | Columns `reply_key`, `reply_due_at`; indexes (`integration_id`, `created_at`) and (`integration_id`, `reply_key`) | The reply columns come from `awaited_replies`. Most reads of `messages` are "this integration, newest first": the message list, dashboards, timings, retention and the health report. Until now they had only one-column indexes to choose from. |
| `queue_items` | Columns `needs`, `due_at`; status `waiting` added | Takes over `flow_waits`. |
| `large_files` | Column `errors_ref` **dropped** | Never written or read: the error report is built from the chunks when it is downloaded. |
| `flow_keys` | Three single-column indexes (`integration_id`, `flow_key`, `done`) replaced by one on (`integration_id`, `flow_key`) | Every lookup asks for both. `done` has only two values, so an index on it doesn't help. |
| `queue_items`, `merge_items`, `flow_keys` | **Oracle only:** recreated with an identity id | Their id had no generated value on Oracle, so no row could ever be added there: the queue, merging and steps in dependency order would have failed on Oracle. Nothing had been run on a live Oracle yet, so the tables are empty there. The upgrade checks this and stops if any rows are found. The models now declare the identity, as the other 33 tables with a numeric id already did. |

### Retention gaps found during the review (fixed in `app/retention.py`)

| Gap | Fix |
|---|---|
| Messages still in progress (queued, waiting for a dependency, merging, a retry scheduled, in review) were deleted or emptied once old enough, losing them half way. | They are left alone until they finish. |
| The payload purge left three copies of message data: `extracted_payload` (fields read from PDFs), `dedup_text` (names and addresses kept for fuzzy duplicate checks) and `retry_payload` (the encrypted output of a dead message). | All three are cleared with the other payloads. |

## 2. All 38 tables and why each stays

### Messages and their history

| Table | What it holds | Verdict |
|---|---|---|
| `messages` | One row per message: status, payloads, timings, reply tracking | Kept. Every message attribute stays here. |
| `message_events` | The timeline of each message | Kept: many rows per message. |
| `business_metrics` | Count and value per message for the business dashboard (item 31) | Kept, separate on purpose: business totals stay after retention deletes the messages. |
| `repair_requests` | Four-eyes repairs: before/after and the approval (item 2) | Kept. |
| `queue_items` | Messages accepted now, processed later: in the queue, or waiting for the steps they depend on | Kept; now also holds the dependency waits. |
| `flow_keys` | The records a message carried, for the steps that depend on it (item 18) | Kept: many keys per message. The rows stay after retention deletes the message, so the records still count as delivered. |
| `merge_windows`, `merge_items` | Open merge windows and the records waiting in each (item 18) | Kept: a window has many items, and items are cleared once the output is built. |
| `large_files`, `large_file_chunks` | Very large files and their chunk checkpoints (item 20) | Kept: restart from the last good chunk needs a row per chunk. |

### Configuration, approval and specifications

| Table | What it holds | Verdict |
|---|---|---|
| `config_files` | The running configurations and XSLT files, shared by all instances (item 48.1) | Kept. |
| `integration_versions` | Every approved version of an integration | Kept: the history, separate from what is running. |
| `change_requests` | Proposed integration changes waiting for a checker | Kept. |
| `specs`, `spec_signoffs` | Specifications and each reviewer's sign-off per round | Kept: many sign-offs per spec. |
| `format_entries`, `format_changes`, `format_comparisons` | The customer's format directory, its maker-checker changes and gap reports | Kept. |
| `reference_tables` | Every version of every reference table, with its approval | Kept. |
| `glossary_terms` | Business glossary (item 44) | Kept. |
| `mapping_memory` | Approved field pairs the smart matcher learns from | Kept. |

Considered and not merged: `change_requests`, `format_changes`, `repair_requests`, the approval columns of
`reference_tables`, and `spec_signoffs` all record a maker, a checker and a decision. One general "approvals" table
was considered. Each holds a different payload, though (a configuration, a format definition, an edited message,
table rows) and is read by its own screen. Merging them would mean a large rewrite with no gain for users.
`integration_versions` is the planned link to Git and environment promotion (items 26 and 27), so it stays as it is
until those are designed.

### Operations and quality

| Table | What it holds | Verdict |
|---|---|---|
| `alert_rules` | Alert rules and when each last fired | Kept. |
| `sla_events` | One row per SLA breach or warning per period, so an alert goes out once | Kept. |
| `regression_runs`, `regression_cases` | Regression test runs and saved test cases (item 28) | Kept. |
| `compliance_runs` | Nightly compliance checks (item 40) | Kept. |
| `drift_findings` | Schema-drift findings and decisions (item 39) | Kept. |
| `match_jobs` | Record-matching runs and results (item 22) | Kept. |
| `protection_rules` | Protected (encrypted) fields and their scope (item 32) | Kept. |

### Running across instances

| Table | What it holds | Verdict |
|---|---|---|
| `integration_state` | Per integration: pick-up position, pick-up lease, missed run, rate-limit slot | New (see above). |
| `scheduler_lease` | The one lease that decides which instance runs the background jobs (item 48.2) | Kept. It is a single row with its own renewal rules. Putting it in `job_state` would mix the lease with job history. |
| `job_state` | When each background job last ran and how it went | Kept. |
| `app_locks` | Named locks on Oracle, where PostgreSQL uses advisory locks | Kept: needed for Oracle. |

### Security and settings

| Table | What it holds | Verdict |
|---|---|---|
| `users`, `user_sessions`, `roles` | Users, signed-in sessions (kept in the database, so a load balancer needs no sticky sessions), roles and permissions | Kept. |
| `audit_events` | Tamper-evident audit log (hash chain) | Kept. |
| `app_settings` | Settings changed in Admin › Settings | Kept. |

## 2a. Added since the review (upgrades 0011 to 0021, up to 26 December 2026)

Eight tables were added after the review, so Parley now has **46**. Each was checked against the same question:
could an existing table hold it? None could without mixing unrelated things.

| Upgrade | Table or column | What for | Why not an existing table |
|---|---|---|---|
| 0011 | `api_definitions` | The partner's published API definition per integration and the baseline it was built on (item 39) | One row per watched definition, with its own baseline and check times |
| 0012 | `replay_jobs` | Replays of a system's history to new targets (item 34) | A background job with progress, pause and resume |
| 0013 | `reconciliations`, `reconciliation_runs` | Reconciliation definitions and each run's results (item 50) | Definition and runs, many runs per definition |
| 0014 | `change_requests.change_set` | Changes made together across many integrations (item 51) | A column: the change requests already exist |
| 0015 | `user_sessions.kind`, `name`, `scope`, `last_used_at` | Agent tokens for the MCP server (item 52) | Columns: a token is a kind of session |
| 0016 | `git_pull_requests`; `change_requests.git_pr`; `integration_versions.git_commit` | Pull requests Parley opened or checked, and the pull request and commit behind each change and version (item 26) | One row per pull request with its own state and checks |
| 0017 | `text_rules` | Fix rules for restricted character sets: the value received and the spelling confirmed, both encrypted, found by a keyed hash (item 57.2) | Not reference tables: values are encrypted, looked up by hash, and changed by operators without maker-checker |
| 0018 | `users.language` | The language each person sees the screens in (item 57.7) | A column of the person |
| 0019 | `incidents` | Every problem Parley finds, numbered INC…, with where, why, fix, history and the tickets raised for it (item 58) | Not `drift_findings` or `message_events`: incidents cover every kind of problem, have their own life (assign, resolve, reopen) and outlive the message |
| 0020 | (data only) | Incident categories fatal, critical, major, minor; existing incidents renamed (item 58.1) | — |
| 0021 | `instances` | Each running Parley process, seen every 30 seconds, so Admin › Licence shows the servers in use (item 11). Rows not seen for a day are deleted | Not `scheduler_lease` (one row, the job leader) or `app_settings` (one value per key, many processes writing at once). The uploaded licence itself is in `app_settings` |

Retention: resolved incidents are deleted with their integration's message records (`app/retention.py`).

## 3. How it was checked

- The developer tests passed on SQLite and PostgreSQL 16. One of them checks that the upgrade scripts produce
  exactly the tables, columns and indexes the code expects.
- A new test fills the old tables at version 0009, upgrades to 0010 and checks every row arrived. It then
  downgrades to 0009 and checks the data came back. It ran on SQLite and PostgreSQL.
- A PostgreSQL database filled by the API test suite (190 messages, 3 replies, 3 pick-up states) was upgraded in
  place from 0009 to 0010.
- The API, screen, performance and engine suites passed, and so did the 128 use-case checks.
- Oracle: the SQL files in `sql/oracle/` were regenerated from the scripts. They have not yet been run on a live
  Oracle database.

## 4. For DBAs

- Back up first, as for any upgrade. Then let Parley upgrade (`python -m app.dbmigrate upgrade`) or run the
  regenerated `sql/<database>/1.1.0_install.sql` file.
- `grants_app_user.sql` is regenerated: it grants `integration_state` and no longer lists the removed tables.
- To go back: `alembic downgrade 0009` moves the data back into the old tables.
