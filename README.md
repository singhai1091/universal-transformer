# Universal Transformer

A configurable B2B middleware that takes requests in **JSON, XML, CSV or TXT** (including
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
export ORDER_JWT_SECRET=a-very-long-test-secret-for-hs256-signing INVOICE_API_KEY=inv-key
uvicorn app.main:app --reload
# open http://localhost:8000
```

Send a message:

```bash
TOKEN=$(python -c "import jwt,time;print(jwt.encode({'exp':int(time.time())+600,'aud':'universal-transformer'},'a-very-long-test-secret-for-hs256-signing'))")
curl -H "Authorization: Bearer $TOKEN" localhost:8000/api/v1/ingest/order-to-sap \
  -d '{"order":{"id":"W-1","date":"2026-12-10","customer":{"id":"42","name":"Tan"},"items":[{"sku":"ab","qty":2,"price":9.5}]}}'
```

The response is SAP-style sales order XML, and the message appears in the UI.

Run tests: `pytest -q`

## Production (Docker)

```bash
cp .env.example .env   # set UT_ADMIN_TOKEN and secrets
docker compose up --build
```

This starts the API and UI on :8000, MQ workers (2 replicas), PostgreSQL, Kafka and RabbitMQ.

## Example integrations (`integrations/`)

| File | Flow | Auth / transport |
|---|---|---|
| `order-to-sap.yaml` | JSON order → SAP sales order XML, response XML → JSON | JWT inbound, OAuth2 outbound (commented) |
| `invoice-xslt.yaml` | XML → XML via XSLT stylesheet | API key |
| `customers-csv.yaml` | CSV → JSON with tag renames and drops | none (local testing only) |
| `stock-flatfile.yaml` | Fixed-width TXT → JSON | RabbitMQ in → Kafka out (disabled by default) |

## Mapping cheat sheet

```yaml
mapping:
  mode: explicit                       # or passthrough (copy everything, then rename/drop)
  fields:
    - {from: order.id, to: SalesOrder.Header.OrderNumber, required: true}
    - {from: "order.items[*].sku", to: "SalesOrder.Items.Item[*].Material", transform: [upper, "pad:18:0"]}
    - {from: order.currency, to: SalesOrder.Header.Currency, default: SGD, lookup: {"S$": SGD}}
    - {to: SalesOrder.Header.@docType, value: OR}     # constant, written as an XML attribute
  rename: {CustomerName: SoldToName}   # rename any tag/key, anywhere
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
