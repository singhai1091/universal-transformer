# TestData

Sample data to load into a running Parley (local or Render) and see every feature working with real
records. Everything here is fictional. Edit any file and load again.

| Folder | What is in it |
|---|---|
| `integrations/` | 8 integrations (ids start with `td-`): a retailer **partner template** and 2 partners, shop orders **routed** to SAP, bulk payments, supplier invoices, **PDF** invoices. They name their systems (`inbound.system`, `outbound.system`) and declare business **metrics**. |
| `reference-tables/` | `fx-rates.csv` (reporting-currency rates for the business dashboard) and `td-plants.csv` (country → SAP plant, used by `td-orders-sap`). |
| `messages/<integration id>/` | 5 or 6 messages per integration, sent in file-name order. |
| `matching/` | Two supplier lists (SAP vendors and CRM suppliers, 6 each) and the matching set-up. |
| `tools/make_messages.py` | Regenerates `messages/` (including the PDFs). You can also edit the files directly. |
| `load.py` | Loads everything through Parley's API. |

## Messages that fail on purpose

| Message | What happens | Where to see it |
|---|---|---|
| `td-shop-orders/06-orders-invalid.json` | A negative order total: rejected by a business rule | Messages (failed), Dashboard |
| `td-bulk-payments/06-batch-duplicate.json` | Repeats batch `PAY-2026-12-01`: rejected as a duplicate | Messages |
| `td-supplier-invoices/06-invoice-no-number.json` | No invoice number: rejected | Messages |
| `td-pdf-invoices/05-invoice-missing-number.pdf` | No invoice number on the PDF: waits for a person | Admin › Approvals › Documents |

## Load it

You need the admin password and a **second user with the approver role**, because every integration
and reference table goes through maker-checker. Create the approver once in Admin › Users. Passwords are
read from environment variables only; never put them in a file in this repo.

```bash
pip install httpx                       # already installed if you run Parley locally
export PARLEY_PASSWORD='<admin password>'
export PARLEY_APPROVER_USER=approver1
export PARLEY_APPROVER_PASSWORD='<approver password>'
python TestData/load.py --url https://<your-parley>.onrender.com     # or http://localhost:8000
```

Without `PARLEY_APPROVER_USER` the script only proposes the changes: approve them in Admin › Approvals,
then run it again with `--skip-tables`. `PARLEY_TOKEN` (the server's `UT_ADMIN_TOKEN`) can be used instead
of the admin password. A user with two-factor sign-in can't be used by the script.

Options: `--skip-tables`, `--skip-integrations`, `--skip-messages`, `--skip-matching`,
`--only td-shop-orders td-bulk-payments` (send messages for some integrations only).

Running it again skips integrations and tables that are already live and unchanged. Messages are sent
again each time (so counts on the dashboard grow); the duplicate check rejects repeated payment batches
and order batches within 24 hours.

## What to look at afterwards

- **Dashboard:** Business row (admin only): value in SGD, Payments, Orders, Invoices; operations numbers below.
- **Map:** Shopify → Shop orders → Orders to SAP → SAP S/4HANA, the retailer template and its partners,
  the `td-plants` table. Click SAP S/4HANA, or search where `customer_name` is used.
- **Admin › Approvals › Documents:** the PDF without an invoice number; correct it and approve.
- **Matching:** SAP vendors vs CRM suppliers, with a review queue for the uncertain pairs.
- **Impact analysis:** edit `td-shop-orders` (e.g. remove a rule) and submit: the dialog shows what changes.

## Change the data

- Edit a message in `messages/`, or change the lists in `tools/make_messages.py` and run
  `python TestData/tools/make_messages.py`.
- Edit an integration in `integrations/` and load again: the change goes through approval like any other.
- `pytest tests/test_testdata.py` checks that every integration still loads and every message still
  transforms.
