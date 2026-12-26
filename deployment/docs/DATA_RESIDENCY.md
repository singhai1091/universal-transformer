# Data residency and data handling

This note is for a bank's risk, compliance and data protection teams, and for the regulators they report to
(for example under MAS Technology Risk Management or RBI guidelines). It describes facts about how Parley
stores and moves data. It doesn't claim that an installation complies with any regulation: that depends on
how the bank installs and runs it.

## Where Parley runs

- **Parley runs entirely in the bank's own environment:** its data centre, private cloud or cloud account.
- **No vendor service:** there is no Parley-hosted service, no licence server, no telemetry, no update check
  and no download at run time.
- The online demo on Render is for fictional data only and isn't part of an installation.
- An installation can run with no internet access at all (`../offline/README.md`).

## What is stored, and where

| Data | Where | Protection |
|---|---|---|
| Messages: the payload as received, as transformed, the partner's response, the reply to the sender, and each value's lineage | Database | Protected fields encrypted (AES-256-GCM) in every stored copy and shown masked; masked fields replaced in stored copies; retention rules delete payloads and then records |
| Request headers of each message | Database | Credential headers (e.g. `Authorization`) stored as `***` |
| Original PDF documents and the fields read from them | Database, with the message | As messages |
| Audit log: who did what, when, from which IP address | Database | Hash-chained, so changes can be detected; kept for audit |
| Users: names, e-mail, password hashes, two-factor secrets, sessions | Database | Passwords hashed; two-factor secrets encrypted with `UT_SECRET_KEY`; session tokens stored as hashes |
| Configurations, approvals, specifications, test cases, repairs, format directory, reference tables, glossary | Database | Test cases and repairs keep protected values encrypted |
| Matching jobs (two lists being matched, e.g. customer records) | Database | Delete jobs when finished if the lists hold personal data |
| Integration configurations (latest approved) and their XSLT files | Database (`config_files`); a working copy in each instance's temporary folder. With `UT_CONFIG_STORE=files`: data volume `integrations/` | Contain no secrets, only secret *names* |
| File-exchange folders: files read from or written for partners, including archived `processed/` and `failed/` files | Data volume `files/` (`UT_FILE_ROOTS`) | As the bank's storage; archive folders need the bank's own clean-up rule |
| Fix rules for restricted character sets: the value as received (e.g. a Chinese or Arabic name) and the spelling confirmed for the target | Database (`text_rules`) | Both values encrypted with `UT_DATA_KEY`; found by a keyed hash, never by the plain value; every change audited |
| Incidents: what happened, why, the likely fix, history; for a failed message the error as the message recorded it (it can quote a field value) | Database (`incidents`) | Resolved incidents are deleted with the message records (same retention days); open incidents are kept until resolved |
| The licence file uploaded in Admin › Licence; each running Parley process (server name, version, start and last-seen times) | Database (`app_settings`, `instances`) | The licence until replaced; a process's row is deleted a day after it was last seen |
| Git pull requests Parley opened or checked, with their state | Database (`git_pull_requests`) | Contain no payloads |
| Each person's screen language | Database (`users.language`) | — |
| Temporary OCR files | `/tmp` of the process, deleted after use | — |
| Logs | Standard output, collected by the bank's log system | Can contain parts of error messages, including a field value from a failed message |

**Not stored by Parley:**
- the passwords, keys and tokens that integrations use; they are read at run time from environment variables
  or the bank's secret manager
- `UT_DATA_KEY` and `UT_SECRET_KEY`

One exception: if `UT_SECRET_KEY` is not set, Parley generates one and keeps it in the database. Admin › About
warns, and production installations should always set it.

**Encryption at rest** beyond protected fields relies on the bank's database and storage encryption (for
example PostgreSQL on encrypted volumes, Oracle or SQL Server TDE), which we recommend.

## What leaves the bank's network, and when

Parley sends data only where its configuration tells it to:

| Data sent | To | When |
|---|---|---|
| Transformed messages | The targets in each integration (APIs, queues, databases, folders) | By design; each integration is approved by maker-checker |
| A field value (e.g. an account number) | A lookup service named in a mapping (`lookup_api`) | Only for integrations that use live lookups |
| Alert texts: counts, integration names, error summaries | The e-mail addresses and webhooks in alert rules | When an alert fires |
| Sign-in requests | The bank's identity provider | With single sign-on |
| Secret names, to fetch their values | The bank's secret manager | With a secret manager configured |
| Field names (and samples only if the administrator allows) | The model server named in Admin › Settings › Envoy | Only if Envoy is switched on with a model; the built-in engine sends nothing |
| Document text and field descriptions | The model endpoint in an integration's `source.options.ai` | Only for document integrations configured with AI extraction |
| Configurations, message status and stored payloads (masked and protected values stay masked), lineage, glossary terms | An AI agent that calls Parley's MCP server (`/mcp`) with an agent token | Only if AI agents are switched on in Admin › Settings, and only what the token's person may see; the agent calls Parley, Parley calls no one |
| Incident number, title, severity, kind, integration, why, likely fix, occurrences, a link back to Parley; for a failed message the error with values, bracketed text and non-Latin words taken out (never payloads) | The bank's Jira, ServiceNow or webhook named in Admin › Settings › Incidents | Only if incidents are set to be raised in those tools; then for each new incident (or when a person raises it) and its updates |
| A card for a new incident: number, category, kind, title, integration, why, likely fix, ticket numbers and links (no error text, no payloads) | The Microsoft Teams channels whose Workflows webhook addresses the bank keeps as secrets, named in Admin › Settings › Incidents › Teams rules | Only for new incidents that match a rule |
| Integration configurations, reference-table rows, the bank's format-directory entries, signed specifications, glossary terms; impact and regression summaries (counts, field names, no payloads) | The bank's Git repository named in Admin › Settings › Git integration | Only if Git integration is switched on: each change as a pull request, and everything on Export to repository; secrets only by name |

The licence is checked on the server against public keys built into Parley: nothing is sent to Parley or anywhere
else to check it, and no usage is reported automatically.

Each of these addresses is set by the bank. A test in Parley's build fails if an external address is ever
hard-coded in the application.

## Retention and deletion

- **Retention:** per integration, or as defaults in Admin › Settings, Parley can:
  - delete payloads after N days, keeping the message record, status and timeline
  - delete whole messages after M days; resolved incidents of that integration older than M days are deleted with
    them (incidents not tied to an integration follow the default)
- **Fix rules** (character sets) stay until a person deletes them (Data maintenance › Operations › Fix rules).
- **Defaults:** none, so data is kept until a rule is set. Set the rules to the bank's policy.
- **Deleted data:** removed from the database. Backups follow the bank's backup retention.
- **Evidence packs** for auditors include sample messages with protected and masked values still masked.

## In transit

- **Users and senders to Parley:** HTTPS, terminated at the bank's proxy or ingress.
- **Parley to the database:** TLS when configured (`sslmode` for PostgreSQL; TLS or native encryption for Oracle; `encryption=require` for SQL Server).
- **Parley to targets:** the protocol in each integration: HTTPS with OAuth2 client credentials, signed JWT, bearer
  token, API key or basic authentication, or the queue's TLS settings; for HTTPS targets and polled APIs,
  optionally a client certificate (mutual TLS) and the partner's private CA, both from the secret store; SFTP
  over SSH with a pinned server key and a key or password from the secret store.

## Related documents

- `HARDENING_CHECKLIST.md`: the settings that keep this true in an installation
- `BACKUP_AND_RESTORE.md`: keys and backups
- `../database/README.md`: least-privilege database users
