# Parley: Architecture

## 1. Problem

In every industry, from banking and insurance to retail, logistics, healthcare,
telecom and the public sector, many applications (core systems, channels, ERPs,
CRMs, partner and regulator interfaces) exchange data, but their request and
response formats rarely match. Every new connection usually needs custom middleware code. Parley replaces that custom code with **configuration**:

* any input (JSON, XML, CSV, TXT flat files) to any output, plus XSLT
* field mapping, tag/key renames, constants, lookups and value conversions, all in a config file
* pluggable transport and auth: HTTP with JWT / OAuth2 / API key / Basic, or message queues (Kafka, RabbitMQ)
* every message stored with request, transformed payload, target response and timeline
* a UI to search messages, find the failure, edit the payload and resend

## 2. Component view

```
                  ┌─────────────────────────────────── Parley ────────────────────────────────────┐
 Source apps      │                                                                               │   Target apps
 (HTTP callers)──►│ Ingest API ─► Inbound auth ─┐                                                 │
                  │                             ├─► Pipeline ─► Transform engine ─► Outbound ─────┼─► HTTP (JWT/OAuth2…)
 Kafka / RabbitMQ►│ MQ workers (consumers) ─────┘      │         (parse→map→serialize│ connectors  │─► Kafka / RabbitMQ
                  │                                    │          + XSLT)            │             │
                  │                                    ▼                             ▼             │
                  │                            Message store (PostgreSQL) ◄── response transform   │
                  │                                    ▲                                           │
                  │  Management API ◄── Web UI (messages · edit & resend · config editor · playground)
                  │        │                                                                      │
                  │        └──► Integration registry (YAML files, versioned in DB)                │
                  └───────────────────────────────────────────────────────────────────────────────┘
```

| Component | Code | Responsibility |
|---|---|---|
| Ingest API | `app/main.py` | `POST /api/v1/ingest/{integration}`: one endpoint per integration |
| Inbound auth | `app/connectors/auth.py` | Verify API key, Basic, bearer, JWT (secret, public key, JWKS), OAuth2 (JWKS or token introspection), required scopes |
| MQ workers | `app/worker.py`, `connectors/kafka.py`, `connectors/rabbitmq.py` | Consume queues, at-least-once (commit/ack after store and process), optional reply topic/queue |
| Pipeline | `app/pipeline.py` | Store → transform → deliver (with retries) → transform response → store; masks PII, redacts credentials |
| Transform engine | `app/transform/` | Format codecs + mapping DSL + secure XSLT |
| Outbound connectors | `app/connectors/` | HTTP (with API key, Basic, bearer, signed JWT, OAuth2 client-credentials with token cache), Kafka, RabbitMQ |
| Registry | `app/registry.py` | Loads/validates integration files, hot reload on change, atomic save |
| Message store | `app/db.py` | `messages`, `message_events` (timeline), `integration_versions` (config audit) |
| Web UI | `app/static/index.html`, `app/static/i18n.js`, `app/static/i18n/*.json` | Every screen (one page); translated in the browser into French, Thai, Greek, Arabic (right to left) and Chinese from per-language catalogues; data never translated |
| Text in every script | `app/text.py`, `app/charsets.py`, `app/translit.py`, `app/fieldwords.py`, `app/pdftext.py` | One Unicode form, cluster-safe lengths and cuts, local digits and dates, encoding detection; restricted character sets (SWIFT X, EDIFACT…) with suggested spellings and encrypted fix rules; field names in five languages; PDF fonts and right-to-left text (item 57) |
| Git integration | `app/gitsync.py`, `app/gitproviders.py`, `app/routes_git.py` | Changes as pull requests, signed webhooks, `parley/checks` status, merge = live (GitHub, GitLab, Azure DevOps, Bitbucket) (item 26) |
| Incidents | `app/incidents.py`, `app/incident_sinks.py`, `app/routes_incidents.py` | Every problem logged as INC…, with where, why and the likely fix; Fix with Envoy; raised in Jira, ServiceNow, a webhook; Teams cards by rule; a 15-second background job (item 58) |

The full list of what Parley does, and what is planned, is in `docs/ROADMAP.md`; the phases in section 8 are the
original plan from the first version.

## 3. Canonical model

Every format is parsed into one neutral tree (objects, lists, values), mapped, then
serialized. Supporting N formats therefore needs N codecs, not N×N converters.

XML convention: attributes become `@name`, mixed text becomes `#text`, and repeated
elements become lists. `<Order id="7"><Item>A</Item><Item>B</Item></Order>` maps to
`{"Order": {"@id": "7", "Item": ["A","B"]}}`.

TXT supports three modes: `lines`, `key_value` and `fixed_width` (for legacy and
IDoc-style flat files, with start/length/alignment/padding per field).

## 4. Integration config (the customer-facing contract)

One file per integration in `integrations/`. The main sections:

```yaml
id: payment-initiation      # URL: /api/v1/ingest/payment-initiation
tenant: demo-bank           # B2B: which customer owns it
inbound:  {type: http|kafka|rabbitmq, auth: {...}, topic/queue...}
outbound: {type: none|http|kafka|rabbitmq, url, method, headers, auth: {...}}
source:   {format: json|xml|csv|txt, options: {...}}
target:   {format: json|xml|csv|txt, options: {root, pretty, delimiter, fields...}}
mapping:
  mode: explicit|passthrough
  fields:  [{from, to, value, default, lookup, transform, required}]
  rename:  {OldTag: NewTag}     # change tag names without code
  drop:    [field, ...]
  wrap:    RootName
xslt:     {pre: file.xsl, post: file.xsl, params: {...}}
response: {source, target, mapping, xslt}   # reshape the target's answer for the caller
mask_fields: [email, phone]                  # masked in the stored copy (gone for good)
protect_fields: [account, nric, passport]   # encrypted in the stored copy, shown masked, real value kept for resend
protect_show: last4                         # last4 | first2last4 | none
```

Path syntax: `order.items[*].sku` (dots, `[n]`, `[*]` for each element).
Value transforms: `upper, lower, trim, int, float, bool, str, list, count, fixed:2, date:%Y-%m-%d->%d.%m.%Y, pad:10:0, prefix:X`.

**Secrets are never in config files.** Fields ending in `_env` name an environment
variable (or a mounted secret from Vault, AWS Secrets Manager or Kubernetes secrets).

## 5. Message lifecycle and storage

`received → transformed → delivered`, or `failed` with `error_stage`
(`parse | mapping | serialize | xslt | delivery | response_*`).
For each message the store keeps the payload as received, the transformed payload,
the target status and body, the payload returned to the caller, headers (with
credentials redacted), the correlation id, attempts, duration and a timeline of
events. A resend creates a **new** message linked by `parent_id`, so the original
evidence is never overwritten. Edits record who made them and an optional note.

## 6. Scalability and reliability (B2B)

* **Stateless API**: run N replicas behind a load balancer. Config is read from a
  shared volume or object store and cached per process by mtime.
* **Workers scale separately** from the API. Kafka consumer groups and RabbitMQ
  competing consumers spread the load across replicas.
* **At-least-once delivery**: offsets and acks are committed only after the message
  is stored and processed. Pass the correlation id downstream for idempotency.
* **Retries with backoff** on 5xx, 408, 429 and 401 (the OAuth token is refreshed).
* **Database**: PostgreSQL with indexes on integration, status, created_at and
  correlation_id. For high volume, partition `messages` by month and move old
  payloads to object storage (S3/Blob) with a retention policy per tenant.
* **Access control**: password + optional/mandatory TOTP two-factor authentication,
  permission-based roles, and maker–checker approval for every integration change
  (`app/security.py`, `app/changes.py`, `app/routes_security.py`).
* **Security**: XSLT runs with all file and network access denied, XML parsing
  doesn't resolve external entities, credentials are redacted from stored headers,
  PII fields are masked, and the admin API is token-protected.

## 7. Technology plan

| Stage | Stack | Purpose |
|---|---|---|
| Now | Python 3.12, FastAPI, SQLAlchemy, SQLite (dev) / PostgreSQL | Build a complete, working product quickly and settle the behaviour |
| Later | Java 21, Spring Boot 3, Spring Security, Spring Kafka/AMQP/JMS (IBM MQ), Saxon, Flyway; enterprise DB (e.g. Oracle or PostgreSQL) | Production platform for banks and large enterprises |

To keep the move cheap, these stay **stable contracts** across both stacks:
the integration YAML format, the REST API paths and payloads, the database tables,
and the web UI (plain HTML/JS calling the REST API). The HTTP-level tests in
`tests/test_api.py` define the expected behaviour that the Java version must also pass.
All DB access goes through SQLAlchemy, so changing the database is a connection-string change.

## 8. Roadmap

| Phase | Scope |
|---|---|
| 1 (this MVP) | Engine, HTTP + Kafka + RabbitMQ, JWT/OAuth2/API key/Basic, message store, UI with edit & resend, config versioning, tests |
| 2 | Async ingest (202 + queue) for bursts, dead-letter queue + scheduled retry, Alembic migrations, Prometheus metrics, OpenTelemetry tracing |
| 3 | Multi-tenant RBAC with SSO (OIDC) for the UI, per-tenant rate limits, quotas, data retention |
| 4 | More connectors (IBM MQ, AWS SQS/SNS, Azure Service Bus, SFTP, ISO 8583, SWIFT MT, HL7/FHIR, EDIFACT/X12, OData), JSONata/JOLT expressions, visual drag-and-drop mapper |
| 5 | Schema validation (JSON Schema/XSD) per integration, AI-assisted mapping suggestions from sample payloads |
