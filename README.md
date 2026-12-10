# Universal Transformer

An industry-neutral, configurable B2B middleware for any landscape where applications
need to exchange data: banking, insurance, retail, logistics, healthcare, telecom or
the public sector. It takes requests in **JSON, XML, CSV or TXT** (including
fixed-width flat files and XSLT), transforms them into whatever format the target
system expects, delivers them over **HTTP (JWT / OAuth2 / API key / Basic)** or
**message queues (Kafka, RabbitMQ)**, and stores every request and response for
issue analysis. A web UI lets support teams find a failed message, fix the payload
and resend it.

Everything about an integration, including formats, field mapping, **tag names**, auth
and queues, lives in a YAML file. Changing a tag name means editing the file (or
the UI editor), not the code.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design.

## Try it online (free, about 5 minutes)

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/singhai1091/universal-transformer)

1. Click the button and sign in to Render with your GitHub account (no credit card needed for the free plan).
2. When asked for `UT_INITIAL_ADMIN_PASSWORD`, type the password you want for the `admin` user.
3. Click **Deploy Blueprint**. The first build takes a few minutes.
4. Open the `https://universal-transformer-xxxx.onrender.com` link and sign in as `admin`.

Free-plan notes: the app sleeps after 15 minutes without traffic, and the next visit takes about a
minute to wake it. Users, messages and config edits are kept in the PostgreSQL database.

## Sign-in and roles

People sign in with a username and password. Sessions use an HttpOnly cookie that expires
after 8 hours. Five failed attempts lock the account or IP for 5 minutes.

| Role | Can |
|---|---|
| viewer | see messages, integrations and stats, run previews |
| operator | + resend messages, original or edited |
| admin | + create, edit and delete integrations, manage users |

The first `admin` account is created on first start from `UT_INITIAL_ADMIN_PASSWORD`. If that
is not set, a random password is printed in the server log. New users get a temporary password
and must change it at first sign-in. For automation, the `X-Admin-Token` header
(`UT_ADMIN_TOKEN`) still works and acts as admin.

## Quick start (local)

```bash
pip install -r requirements-dev.txt
export CHANNEL_JWT_SECRET=a-very-long-test-secret-for-hs256-signing STATEMENT_API_KEY=stmt-key
export UT_INITIAL_ADMIN_PASSWORD='Admin#2026'
uvicorn app.main:app --reload
# open http://localhost:8000 and sign in as admin / Admin#2026
```

Send a message:

```bash
TOKEN=$(python -c "import jwt,time;print(jwt.encode({'exp':int(time.time())+600,'aud':'universal-transformer','scope':'payments.write'},'a-very-long-test-secret-for-hs256-signing'))")
curl -H "Authorization: Bearer $TOKEN" localhost:8000/api/v1/ingest/payment-initiation \
  -d '{"batch":{"id":"B-1","debtor":{"name":"Demo Trading","account":"100200300","bic":"demobank"},
       "payments":[{"reference":"E2E-1","amount":1250.5,"currency":"sgd","purpose":"supplier",
                    "creditor":{"name":"Lim Supplies","account":"900800700"}}]}}'
```

The response is ISO 20022-style pain.001 XML, and the message appears in the UI.

Run tests: `pytest -q`

## Production (Docker)

```bash
cp .env.example .env   # set UT_INITIAL_ADMIN_PASSWORD and the secrets
docker compose up --build
```

This starts the API and UI on :8000, MQ workers (2 replicas), PostgreSQL, Kafka and RabbitMQ.

## Example integrations (`integrations/`)

The samples use banking flows. Nothing in the engine is banking-specific: a
retail order, an insurance claim or an HL7 lab result is just another config file.

| File | Flow | Auth / transport |
|---|---|---|
| `payment-initiation.yaml` | JSON bulk payment → ISO 20022 pain.001 XML; pacs.002 status XML → JSON | JWT with scope inbound, OAuth2 outbound (commented) |
| `statement-xslt.yaml` | camt.053 statement XML → ledger XML via XSLT | API key |
| `kyc-customers-csv.yaml` | Onboarding CSV → KYC JSON with tag renames and drops | none (local testing only) |
| `card-settlement-flatfile.yaml` | Fixed-width card settlement file → JSON events | RabbitMQ in → Kafka out (disabled by default) |

## Mapping cheat sheet

```yaml
mapping:
  mode: explicit                       # or passthrough (copy everything, then rename/drop)
  fields:
    - {from: batch.id, to: Document.GrpHdr.MsgId, required: true}
    - {from: "batch.payments[*].amount", to: "Document.PmtInf.CdtTrfTxInf[*].Amt.InstdAmt.#text", transform: "fixed:2"}
    - {from: "batch.payments[*].currency", to: "Document.PmtInf.CdtTrfTxInf[*].Amt.InstdAmt.@Ccy", transform: upper}
    - {from: "batch.payments[*].purpose", to: "Document.PmtInf.CdtTrfTxInf[*].Purp.Cd", lookup: {salary: SALA, "*": OTHR}}
    - {to: Document.PmtInf.PmtMtd, value: TRF}        # constant
  rename: {Ustrd: Unstructured}        # rename any tag/key, anywhere
  drop: [internalNotes]
```

## API

| Method | Path | Auth |
|---|---|---|
| POST | `/api/v1/ingest/{integration}` | per integration |
| GET | `/api/v1/messages?integration=&status=&q=&since_hours=` | viewer |
| GET | `/api/v1/messages/{id}` | viewer |
| POST | `/api/v1/messages/{id}/resend` `{payload?, note?}` | operator |
| GET | `/api/v1/integrations/{id}` | viewer |
| PUT/DELETE | `/api/v1/integrations/{id}` | admin |
| GET | `/api/v1/integrations/{id}/versions` | viewer |
| POST | `/api/v1/transform/preview` | viewer |
| GET | `/api/v1/stats` | viewer |

Management calls use the sign-in session cookie (with header `X-UT-CSRF: 1` on changes) or the
`X-Admin-Token` header. Auth endpoints: `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`,
`GET /api/v1/auth/me`, `POST /api/v1/auth/password`; users: `GET/POST /api/v1/users`,
`PATCH /api/v1/users/{id}` (admin). Interactive docs are at `/docs`.
