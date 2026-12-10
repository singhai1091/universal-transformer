# Demo formats (FICTIONAL)

Everything in this folder is **made up** for Parley demos and tests. None of it is a real bank,
scheme or standards-body format. Parley ships an empty format directory: each customer uploads
the formats it holds licences or memberships for.

| File | What it is |
|---|---|
| `demo-bank-payment-v1.xsd` | A fictional XML payment format, defined as an XSD |
| `demo-clearing-credit-transfer-v2.csv` | A fictional clearing format, defined in Parley's spreadsheet template |
| `legacy-payment-sample.json` | A fictional "legacy" payment file to compare against the two formats above |

Try it: Format directory → Add format → upload the XSD (standard "Demo Bank", message type
"DemoPayment", version "1"), get it approved, then **Compare** it with `legacy-payment-sample.json`.
