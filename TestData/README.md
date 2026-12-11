# TestData

Banking sample data to load into a running Parley (local or Render) and see every feature working
with real records. Everything here is fictional: names, accounts, BICs and amounts. Edit any file and load again.

| Folder | What is in it |
|---|---|
| `integrations/` | 9 banking integrations (ids start with `td-`), described below. They name their systems (`inbound.system`, `outbound.system`) and declare business **metrics**. |
| `reference-tables/` | `fx-rates.csv` (rates into SGD for the business dashboard) and `td-branch-bic.csv` (branch code → BIC, used by core-banking posting). |
| `messages/<integration id>/` | 5 or 6 messages per integration, sent in file-name order. |
| `matching/` | Core-banking customers and CRM contacts (6 each) and the matching set-up. |
| `tools/make_messages.py` | Regenerates `messages/` (including the PDFs). You can also edit the files directly. |
| `load.py` | Loads everything through Parley's API. |

## The banking flows

| Integration | From → to | Shows |
|---|---|---|
| `td-corporate-template` | Corporate payment file (CSV) → bank payment instruction | Partner template |
| `td-client-harbour`, `td-client-sunrise` | Each client's own file layout | Partners extending the template; Sunrise uses `;` and its own column names |
| `td-channel-payments` | Internet banking bulk payments | Validation, duplicate check, masking, **split and route** each payment |
| `td-core-banking-posting` | Every routed payment → Core banking (T24) posting (XML) | Reference-table lookup (branch BIC) |
| `td-sanctions-screening` | Routed payments above 50,000 → Sanctions screening | Content-based routing |
| `td-swift-mt103` | SWIFT MT103 → ISO 20022 pacs.008 | SWIFT MT reading, the MT103 → pacs.008 mapping |
| `td-card-settlement` | Card switch fixed-width file (cents) → Fraud monitoring | Fixed width, calculation (cents → dollars) |
| `td-kyc-onboarding` | Account-opening forms (PDF) → Compliance platform | PDF reading, document review, ID masked to last 4 |

## Service levels (SLAs)

| Integration | SLA |
|---|---|
| `td-channel-payments` | Each batch done within 10 minutes |
| `td-client-harbour` | Done within 15 minutes; daily payment file by 10:00 (Singapore time), Monday to Friday |
| `td-swift-mt103` | Each MT103 done within 5 minutes |
| `td-card-settlement` | Settlement file by 07:00 (Singapore time), every day |

They show on the Dashboard under Service levels. The arrival SLAs depend on when you load the data: load
after 10:00 and the Harbour file is "breached (arrived late)", which is the point of the test. Add an alert
rule of kind "SLA at risk or breached" (Admin › Settings › Alerts) to get e-mails or Teams/Slack messages.

## Messages that fail on purpose

| Message | What happens | Where to see it |
|---|---|---|
| `td-channel-payments/05-batch-invalid-currency.json` | Currency `SGX`: rejected by a business rule | Messages (failed), Dashboard |
| `td-channel-payments/06-batch-duplicate.json` | Repeats batch `IB-2026-12-01`: rejected as a duplicate | Messages |
| `td-swift-mt103/06-mt103-no-reference.txt` | No `:20:` reference: rejected | Messages |
| `td-kyc-onboarding/05-form-missing-passport.pdf` | No passport number on the form: waits for a person | Admin › Approvals › Documents |

## Load it

Step-by-step for Windows (PowerShell): **[HOW-TO-LOAD.md](HOW-TO-LOAD.md)**.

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
`--only td-channel-payments td-swift-mt103` (send messages for some integrations only).

Running it again skips integrations and tables that are already live and unchanged. Messages are sent
again each time (so counts on the dashboard grow); the duplicate check rejects repeated internet-banking
batches within 24 hours.

## What to look at afterwards

- **Dashboard:** Business row (admin only): value in SGD, Payments, Corporate payments, SWIFT transfers,
  Card transactions, KYC applications; operations numbers below.
- **Map:** Internet banking → payments → Core banking (T24) and Sanctions screening; the corporate template
  and its two clients; the `td-branch-bic` table. Click "Core banking (T24)", or search where `amount` is used.
- **Admin › Approvals › Documents:** the KYC form without a passport number; correct it and approve.
- **Matching:** core-banking customers vs CRM contacts, with a review queue for the uncertain pairs.
- **Impact analysis:** edit `td-core-banking-posting` (e.g. rename `TxnRef`) and submit: the dialog shows what changes.

## Change the data

- Edit a message in `messages/`, or change the lists in `tools/make_messages.py` and run
  `python TestData/tools/make_messages.py`.
- Edit an integration in `integrations/` and load again: the change goes through approval like any other.
- `pytest tests/test_testdata.py` checks that every integration still loads and every message still
  transforms.
