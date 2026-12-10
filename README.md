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

## Quick start (local)

```bash
pip install -r requirements-dev.txt
export CHANNEL_JWT_SECRET=a-very-long-test-secret-for-hs256-signing STATEMENT_API_KEY=stmt-key
uvicorn app.main:app --reload
# open http://localhost:8000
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
cp .env.example .env   # set UT_ADMIN_TOKEN and secrets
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
| GET | `/api/v1/messages?integration=&status=&q=&since_hours=` | admin |
| GET | `/api/v1/messages/{id}` | admin |
| POST | `/api/v1/messages/{id}/resend` `{payload?, note?}` | admin |
| GET/PUT/DELETE | `/api/v1/integrations/{id}` | admin |
| GET | `/api/v1/integrations/{id}/versions` | admin |
| POST | `/api/v1/transform/preview` | admin |
| GET | `/api/v1/stats` | admin |

Admin calls use the `X-Admin-Token` header (`UT_ADMIN_TOKEN`). Interactive docs are at `/docs`.
