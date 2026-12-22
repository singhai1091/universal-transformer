# Parley: brand and pitch

Our reference for how we name, describe and pitch the product. Keep sales material, the website,
the pitch deck and the product itself in line with this page.

## The basics

| | |
|---|---|
| **Name** | Parley |
| **Category** | Enterprise Data Interoperability Platform |
| **Tagline** | Where every system meets. |
| **Lock-up** | Parley · Enterprise Data Interoperability Platform · Where every system meets. |

The name is short and memorable but doesn't say what we do; the category line does. Use them together
wherever there is room (login page, website header, spec documents, deck title slide).

## Positioning line (use today)

> **Parley: the Enterprise Data Interoperability Platform.** Connect applications, partners and
> legacy systems through governed, no-code transformation, with sign-off, validation and monitoring
> built in.

Short version (one sentence for a profile or an email signature):

> Parley turns your mapping sheets and sample files into governed, signed-off integrations in days,
> not months.

## Vision (pitch deck, investors)

> Every enterprise system should be able to talk to every other, safely. Parley is building the
> interoperability layer for regulated businesses: any application, API, file, message, database or
> partner, connected through intelligent transformation, validation and governance that auditors trust.

The vision may name what is still on the roadmap (databases, ERP, AI, orchestration). The positioning
line and product claims may not.

## Who Parley is for

Organisations of **any size, in any industry**: from one team's first integration to a global bank's estate
of thousands of integrations and partners. Banks, NBFCs and payment companies, and enterprises in retail,
manufacturing, logistics, healthcare, government and technology.

Where we start: financial services in Singapore, India and Southeast Asia, where our accelerators and
regulatory evidence (MAS TRM, RBI) are strongest. That is a starting market, not a limit on size or industry.
Never describe Parley as a product for small or mid-size customers only.

## Why Parley (the three things we lead with)

1. **What's signed is what runs.** Every integration has a specification signed off for exactly the
   configuration that is live, with maker-checker, four-eyes repairs, a tamper-evident audit log and a
   one-click audit pack.
2. **Start from what teams already have.** Mapping spreadsheets, sample files, XSDs, the bank's own
   format directory and ready-made accelerators (pain.001, camt.053, MT103 ↔ pacs.008…) become
   tested integrations in hours.
3. **Built for operations and regulators, at any scale.** Dashboard, calendar, alerts, retries and dead
   letters, validation and duplicate checks; runs on-premise and offline, from one server to a Kubernetes
   estate, with a price per environment that grows with the customer.

## Proof points

- **132 use cases across 8 industries** in the use-case library (`test-automation/use-cases/`): 119 run today end to end,
  11 run with a named gap, 2 are prepared for the roadmap. Every runnable one is re-tested on each
  release. Client document: `test-automation/reports/client/Parley use-case library.pdf` (regenerate before sending).
- **27 common industry problems assessed** (`docs/client/INDUSTRY_PROBLEMS.md`): 25 solved today, 1 partly,
  0 planned, 1 out of scope. Client document: `docs/client/Parley industry problems and solutions.pdf`
  (regenerate with `python docs/client/build.py`). The open items have their own client document,
  `docs/client/Parley open items and plan.pdf`: what works today, how customers handle the rest today, what is coming.
- **14 formats, 31 worked examples** in the format catalogue (`test-automation/formats/`), all re-tested on each
  release. Client document: `test-automation/reports/client/Parley format catalogue.pdf`.

## Claims check: what we can say today

Bank buyers run due diligence. One overclaim costs trust in everything else. Update this table when a
roadmap item ships.

| Claim | Status | How to say it today |
|---|---|---|
| Files, documents, messages, APIs, partners, legacy systems | ✅ | JSON, XML, CSV, YAML, Excel (input), EDI (X12, EDIFACT, TRADACOMS), HL7 v2, mainframe files (EBCDIC, COBOL copybooks), PDF and scanned documents (input), XBRL, text, fixed-width, XSLT, SWIFT MT; UTF-8/UTF-16/Windows code-page input and output (Windows-1252, ISO-8859-1, Shift-JIS...); HTTPS with JWT/OAuth2 and client certificates (mutual TLS); message queues; SFTP |
| Governance, validation, monitoring | ✅ | Lead with it |
| No-code | 🟡 | "No-code for most work": wizard, accelerators, validation screen; YAML stays visible for experts |
| AI-assisted mapping | 🟡 | "Smart mapping that learns from your approved mappings." Don't say "AI-powered" until roadmap item 17 ships |
| Databases, ERP, marketplaces | ✅ | "Connects to databases, ERP and marketplace APIs, file exchange folders, SFTP servers and e-mail inboxes"; native SAP RFC and IoT protocols (MQTT, OPC UA) are on the roadmap (item 15) |
| Enrichment | ✅ | "Reference tables your team maintains (FX rates, tax rates, code maps), approved and versioned, and live lookups to your APIs and databases while a message is transformed" |
| Calculations (tax, FX, totals, rounding) | ✅ | "Exact decimal calculations with each market's rounding rules" |
| Orchestration | ✅ | "Content-based routing, one-to-many delivery, splitting, filtering, merging many messages into one file or report, pick-ups at set times, replies matched to the messages they answer (e.g. pain.002 to pain.001), with alerts when a reply is late or a rejection, steps in dependency order (e.g. accounts before contacts before deals), an undo (e.g. a cancellation) when a later step fails, and a drawn flow of every integration and message" (item 18) |
| Excel files as messages | ✅ | "Reads Excel workbooks directly" |
| EDI (X12, EDIFACT, TRADACOMS) and HL7 v2 | ✅ | "Reads and writes EDI and HL7 v2, with envelopes and control counts; message definitions are yours" |
| PDF as messages | ✅ | "Reads PDF and scanned documents (OCR) into fields and line tables; anything uncertain is checked by a person against the original." Optional AI extraction with a model the customer approves. Still don't say "AI-powered": the AI is an option, not the engine |
| Very large files (GB scale) | 🟡 | "Reads very large files record by record in chunks with memory that stays flat, resumes a stopped file from its last good chunk, sets bad records aside and reconciles counts and control totals before delivery." Don't quote throughput for 5–100 GB files until item 20's performance suite publishes it |
| Any size of organisation | 🟡 | "From a single server to Kubernetes and OpenShift with any number of instances, on PostgreSQL, Oracle or SQL Server: no shared storage needed, background jobs run once across instances, a queue that absorbs bursts with priority lanes and per-partner rate limits, and Prometheus, JSON logs and OpenTelemetry for your monitoring." Don't quote message volumes or say "proven at the largest banks" until the load tests and benchmark of item 48 are published |
| Security due diligence | 🟡 | "A software bill of materials in every release, and the code and image scanned for known vulnerabilities on every change and every week." Don't claim signed images, a penetration test or a support policy until they exist (item 48) |
| Onboarding thousands of partners | ✅ | "Partner templates and bulk onboarding from a spreadsheet, each partner approved" (partner self-service portal on the roadmap, item 21) |
| Fuzzy matching / golden records | ✅ | "Matches records across systems with a review queue, golden records and a cross-reference" |

## Words we use and avoid

- **Use:** interoperability, governed, signed off, audit-ready, maker-checker, your own formats, offline.
- **Avoid:** "universal", "fabric", "any-to-any", "AI-powered" (until item 17), "seamless", "revolutionary".
- We never ship or resell standards content (SWIFT, CBPR+, MEPS+, NPCI…). The customer owns its format
  directory; we say "works with the definitions you already hold".

## Alternatives we considered

- **"Universal Enterprise Transformation Fabric"**: kept as inspiration for the vision. Not used as a
  name or category: "fabric" puts us against the largest vendors, and "universal" promises everything.
- **"Universal Transformer"**: the original working name.

## Logo (decided 11 Dec 2026): "The meeting point"

Two lines from each side, brass from the left and teal from the right, meet at one point: "Where every system meets", drawn.

| File | Use |
|---|---|
| `app/brand/mark.svg` | light backgrounds, browser tab icon, Word headers (centre dot in petrol `#0B2F35`) |
| `app/brand/mark-dark.svg` | dark backgrounds: app header, login page, PDF header band (centre dot white) |
| `app/brand/mark.png`, `mark-on-dark.png` | PNG copies for PDF and Word, built with `python tools/build_brand.py` |

Colours: brass `#D4A84B` (`#C9962E` on white), teal `#0E7C7B` (`#2BB3A6` on dark), petrol `#0B2F35`.
Every generated document (specifications, gap analyses, audit packs, client documents) takes the logo, name and
tagline from `app/brand.py`, so changing the logo means replacing the two SVG files and running the build script.
