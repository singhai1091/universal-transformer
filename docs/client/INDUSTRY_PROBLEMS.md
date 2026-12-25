# Industry problems and how Parley solves them (internal review)

Assessed 2026-12-25. Source: `docs/client/industry-problems.yaml`; regenerate with `python docs/client/build.py`. The client version (PDF / Word) leaves out roadmap item numbers.

**31 problems:** ✅ 27 solved today · 🟡 3 partly solved · ⬜ 0 planned · ➖ 1 out of scope

| ID | Problem | Status | Roadmap | Proof (use cases) |
|---|---|---|---|---|
| P01 | Different data formats | ✅ Solved today | — | RET-01, RET-06, RET-10, BNK-02, BNK-17, MFG-09, AI-01 |
| P02 | Legacy systems cannot talk to modern systems | ✅ Solved today | — | BNK-16, GOV-09, BNK-01, SAS-01, SAS-07 |
| P03 | EDI integration | ✅ Solved today | — | RET-17, MFG-05, LOG-09, LOG-19 |
| P04 | API incompatibility | ✅ Solved today | — | SAS-02, SAS-03, RET-19, AI-06, AI-07 |
| P05 | Data trapped in PDFs, Word files and photos | ✅ Solved today | — | AI-01, AI-02, RET-18, BNK-09, GOV-02, HLT-07, AI-05, AI-11, AI-12 |
| P06 | ERP integration challenges | ✅ Solved today | — | RET-15, LOG-05, LOG-06, MFG-01, MFG-11, BNK-13 |
| P07 | Multi-country standards | ✅ Solved today | — | RET-12, RET-13, BNK-11, RET-08, MFG-07, BNK-04 |
| P08 | Retail partner onboarding (one format, many retailers) | ✅ Solved today | — | RET-02, RET-03, RET-04, RET-11, RET-17 |
| P09 | Supplier integration at scale | ✅ Solved today | — | MFG-06, MFG-07, LOG-16, RET-10 |
| P10 | Master data synchronisation | ✅ Solved today | — | RET-05, RET-19, MFG-13, BNK-07, SAS-10 |
| P11 | Replacing a system | 🟡 Partly solved | 34 | — |
| D01 | Contract conversion | ➖ Out of scope | 17 | AI-03 |
| D02 | Invoice processing | ✅ Solved today | — | MFG-06, AI-01 |
| D03 | Purchase order processing | ✅ Solved today | — | RET-15, RET-17, SAS-05, RET-18, AI-02 |
| R01 | Product catalogue syndication | ✅ Solved today | — | RET-01, RET-02, RET-03, RET-04, RET-05, RET-06 |
| R02 | Inventory synchronisation | ✅ Solved today | — | RET-07, RET-08, RET-09, LOG-07 |
| R03 | Price synchronisation | ✅ Solved today | — | RET-12, RET-13, RET-11, RET-14 |
| B01 | SWIFT message conversion (MT to MX / ISO 20022) | ✅ Solved today | 8 | BNK-01, BNK-02, BNK-15 |
| B02 | Regulatory reporting | ✅ Solved today | — | BNK-04, BNK-05, BNK-06 |
| H01 | Hospitals cannot exchange data | ✅ Solved today | — | HLT-01, HLT-02, HLT-03, HLT-09, HLT-10, HLT-11, HLT-16, HLT-17 |
| L01 | Carriers use different standards | ✅ Solved today | — | LOG-02, LOG-03, LOG-04, LOG-09, LOG-10, LOG-11, LOG-14, LOG-20 |
| T01 | Schema mismatch (missing or renamed fields) | ✅ Solved today | — | AI-06, HLT-15 |
| T02 | Data type mismatch | ✅ Solved today | — | RET-02, BNK-02 |
| T03 | Invalid data (e.g. 31/02/2026) | ✅ Solved today | — | BNK-03, HLT-15 |
| T04 | Character encoding issues | ✅ Solved today | — | — |
| T05 | Very large files (5–100 GB) | 🟡 Partly solved | 20 | — |
| T06 | Duplicate records | ✅ Solved today | — | SAS-10 |
| T07 | Error handling, retries and visibility | ✅ Solved today | — | BNK-21, RET-21 |
| T08 | Integration changes outside the team's version control | 🟡 Partly solved | 27 | — |
| T09 | Names and text in other scripts lost or garbled | ✅ Solved today | — | — |
| T10 | Integration problems found late, worked by hand and tracked outside the tool | ✅ Solved today | — | — |

## Major industry problems

### P01 · Different data formats — ✅ Solved today

**The problem:** Teams convert CSV, Excel, XML, JSON, EDI, flat files, PDF and proprietary formats by hand, which is slow and error-prone.

**Parley today:** Parley converts between JSON, XML, CSV (any delimiter), YAML, EDI (X12, EDIFACT, TRADACOMS), HL7 v2, fixed-width flat files, key=value text, SWIFT MT and mainframe (EBCDIC) files, with XSLT for complex XML. Any source can become any target through one configurable mapping, without code. Excel workbooks are read directly, both as messages and as mapping sheets. PDF and Word documents and photos or scans (PNG, JPEG, TIFF) are read into fields and line tables, with a person checking anything uncertain.

**Shown in use cases:** RET-01, RET-06, RET-10, BNK-02, BNK-17, MFG-09, AI-01

### P02 · Legacy systems cannot talk to modern systems — ✅ Solved today

**The problem:** Mainframe and COBOL-era systems hold critical data that Salesforce, Dynamics 365, ServiceNow or Shopify cannot read.

**Parley today:** Parley reads fixed-width mainframe extracts and SWIFT MT text and turns them into the JSON or XML that modern platforms expect, delivering over HTTPS with OAuth2/JWT or message queues (Kafka, RabbitMQ). SaaS platforms are reached through their APIs both ways: delivery over HTTPS with OAuth2/JWT, and pulling records page by page (changed since the last run). Mainframe files are read and written directly: EBCDIC (or ASCII) records laid out by the COBOL copybook, with packed decimals (COMP-3), binary fields, signed numbers, OCCURS and REDEFINES.

**Shown in use cases:** BNK-16, GOV-09, BNK-01, SAS-01, SAS-07

### P03 · EDI integration — ✅ Solved today

**The problem:** B2B partners still exchange purchase orders, invoices, shipping notices and inventory in X12, EDIFACT or TRADACOMS, while others send custom XML.

**Parley today:** Parley reads and writes ANSI X12, UN/EDIFACT and TRADACOMS: separators and release characters, composite elements, segment loops (line items, parties, shipment hierarchy) and the envelopes, with control counts (SE/GE/IEA, UNT/UNZ, MTR/END) filled in automatically. EDI messages map to and from XML, JSON, CSV or the ERP's format like any other message, and custom-XML partners work alongside. Message definitions come from your own format directory; Parley ships no EDI standards content.

**Shown in use cases:** RET-17, MFG-05, LOG-09, LOG-19

### P04 · API incompatibility — ✅ Solved today

**The problem:** Every system names and shapes fields differently ("customerName" vs "full_name"), so each connection needs costly mapping work and breaks when an API changes.

**Parley today:** No-code field mapping with renames, value transforms, lookups and defaults; smart mapping suggestions with the reason for each match; Envoy, an optional assistant switched on by your administrator, drafts whole mappings with a confidence per rule and writes rules from plain words, on its built-in engine or on a model your bank runs inside its own network; schema validation of input and output; every configuration versioned with maker-checker approval and a signed specification, so API changes are controlled and traceable. Parley notices when a sender's messages change shape (a field stops arriving, a new one appears), suggests the likely replacement field and turns it into a mapping change for a second person to approve. A new version of a format shows what changed and which integrations it puts at risk. The partner's published API definition (OpenAPI or WSDL) is checked every night against the version each integration was built on, so a removed, renamed or newly mandatory field is reported before any message fails, with a suggested fix tested on recent messages. When a field is renamed or an address moves, one change updates every integration that has it, tested on recent messages and approved once; any message can be run step by step, delivering nothing, to see exactly what each step does.

**Shown in use cases:** SAS-02, SAS-03, RET-19, AI-06, AI-07

### P05 · Data trapped in PDFs, Word files and photos — ✅ Solved today

**The problem:** Invoices, purchase orders, contracts and shipping documents arrive as PDFs, Word files or photos and are keyed in by hand.

**Parley today:** PDF documents are read directly: text PDFs exactly, and scanned pages through OCR. Extraction rules take the fields (after a label, or by pattern) and the repeating lines (invoice and order lines), turning amounts and dates into proper values. Where the layout differs by sender, an optional AI model you approve (on your own servers if needed) fills the remaining fields. Every field records where it came from, and documents with a missing field, an unread line, OCR text or AI values wait for a person to check them against the original PDF before the message continues. Word documents (contracts, forms) are read the same way, tables included, and photos or scans of a document (PNG, JPEG, TIFF) through OCR, always checked by a person who sees the picture beside the fields. Then Parley validates, maps and delivers the data like any other message, keeping the original file with the message for audit.

**Shown in use cases:** AI-01, AI-02, RET-18, BNK-09, GOV-02, HLT-07, AI-05, AI-11, AI-12

### P06 · ERP integration challenges — ✅ Solved today

**The problem:** SAP, Oracle, Dynamics 365, NetSuite and Infor are configured differently at every customer, with different schemas, field names and export formats.

**Parley today:** Parley normalises ERP data through per-customer mappings (orders, deliveries, BOMs, invoices, journals) and starts from what the team has: sample files, the ERP's XSDs, or the mapping spreadsheet. Parley connects to ERPs through their standard interfaces: OData and REST APIs (sending, and pulling page by page), database tables and views (reading new rows by watermark, inserting or updating rows in one transaction), file exchange folders (IDoc and flat files picked up and written), and SFTP servers (files picked up and uploaded, with the server's identity checked and an optional checksum file). Connection secrets stay in the bank's secret store, never in the configuration.

**Shown in use cases:** RET-15, LOG-05, LOG-06, MFG-01, MFG-11, BNK-13

### P07 · Multi-country standards — ✅ Solved today

**The problem:** Date formats, currencies, tax fields, character sets and regulatory formats differ by country, causing silent data mismatches.

**Parley today:** Date reformatting (e.g. DD/MM/YYYY to ISO), currency-code checks (ISO 4217), currency conversion with the FX rate valid on the transaction date, tax calculations with dated tax rates, each country's rounding rule (2 decimals, cash rounding, nearest 100), amounts in each currency's decimals, any input character set (UTF-8, UTF-16, Windows code pages, ISO-8859), and regulatory XML validated against the regulator's own schema. Rates and codes live in reference tables your team maintains, with maker-checker approval and version history.

**Shown in use cases:** RET-12, RET-13, BNK-11, RET-08, MFG-07, BNK-04

### P08 · Retail partner onboarding (one format, many retailers) — ✅ Solved today

**The problem:** Suppliers must maintain a different integration for each retailer (JSON for Amazon, EDI for Walmart, XML for Target).

**Parley today:** The same internal product, order or inventory data is published to several retailers, each with its own mapping, created quickly from templates and accelerators. EDI retailers (X12, EDIFACT, TRADACOMS) are handled like any other format. One internal message is routed to every retailer in a single flow (one-to-many, by content, item by item), and new retailers are onboarded from a partner template: a spreadsheet of retailers becomes one approved integration each, and a change to the template reaches all of them.

**Shown in use cases:** RET-02, RET-03, RET-04, RET-11, RET-17

### P09 · Supplier integration at scale — ✅ Solved today

**The problem:** Manufacturers receive Excel, CSV, XML, EDI and e-mail attachments from hundreds or thousands of suppliers with no standard.

**Parley today:** Each supplier format is standardised into one internal format; new suppliers are set up from a sample file or spreadsheet in minutes, smart mapping learns from every approved mapping, and the format directory shows how a supplier's file differs from your standard. Supplier Excel workbooks are read directly as messages. EDI files from suppliers are read directly. Suppliers are onboarded in bulk from a partner template and a supplier list, each through approval. Supplier files sent by e-mail are collected from the mailbox (approved senders only) and processed. Suppliers that exchange files over SFTP are collected from and delivered to directly.

**Shown in use cases:** MFG-06, MFG-07, LOG-16, RET-10

### P10 · Master data synchronisation — ✅ Solved today

**The problem:** Product catalogues, customer records, inventory and prices drift apart across systems, causing duplicates, wrong prices and stock mismatches.

**Parley today:** Consistent transformation of master data between systems with validation and duplicate detection on key fields, so the same record is not sent twice. Records from two systems are matched by similarity (names, addresses, phones, e-mails, dates; typos, word order, accents and company suffixes tolerated), with uncertain pairs in a review queue for a person to decide. Matched records become golden records by survivorship rules (which system wins, longest or newest value), and a cross-reference table (system id to golden id) is approved and then used by every mapping. Data moved in several files is taken in dependency order: contacts wait until their accounts are delivered, and deals until both are, whatever order the files arrive in. Two systems are reconciled on a schedule: records only one has and fields that differ (with a tolerance for amounts and dates), who wins per field, and the fixes sent as normal messages. In a two-way sync, a change Parley delivered isn't sent back again when the other system echoes it. Any customer, product or supplier can be looked up by an id from any system to see its id in every other system and the messages about it, and business terms that different integrations define in different ways (such as "net amount" with and without tax) are listed so one definition can be agreed.

**Shown in use cases:** RET-05, RET-19, MFG-13, BNK-07, SAS-10

### P11 · Replacing a system — 🟡 Partly solved

**The problem:** When a vendor replaces one application with another, the new one needs years of history, usually moved by a one-off migration project and scripts.

**Parley today:** Parley keeps every message each system sent. When a system is replaced, its successor's integration is built in Parley and the messages of any period are replayed to it, as they were originally sent: checked first without sending anything, then in the background batch by batch, with pause and resume. A system that joins later gets the same history; nothing is sent twice to the same system. After the move, an extract of the old system is reconciled with what Parley delivered to the new one, record by record, and the differences are fixed as normal messages.

**Still missing:** Changes made directly inside the old system, which were never sent through Parley, need a one-time extract from it; a guided side-by-side run of the old and new systems before switching over is on the roadmap. → roadmap item 34

## Document problems

### D01 · Contract conversion — ➖ Out of scope

**The problem:** Legal teams convert contracts between PDF and Word and need key terms as structured data.

**Parley today:** Converting documents between PDF and Word is a job for document-management tools; Parley does not aim to replace them. Key terms (parties, dates, term, renewal and notice periods, liability cap) are read from contract PDFs and Word documents into structured data and checked by a person.

**Still missing:** Key terms are extracted from contracts that follow a known template today. Contracts in other parties' own wording need the optional AI extraction with a model endpoint you provide, checked by a person. → roadmap item 17

**How customers handle it today:** Keep converting contracts with your document-management or e-signature tools. Where key terms are captured in a contract system, Parley moves them between systems like any other data.

**What is coming:**
- Ship ready-made extraction set-ups for common contract types, with AI extraction for the clauses that vary.

**Shown in use cases:** AI-03

### D02 · Invoice processing — ✅ Solved today

**The problem:** Invoices arrive as PDFs, images and e-mails and are keyed into the ERP by hand.

**Parley today:** Structured e-invoices (XML, EDI, CSV, Excel) are validated and posted to the ERP, including invoices that arrive as e-mail attachments from approved senders. PDF and scanned invoices are read into header fields and invoice lines, checked by a person when anything is uncertain, and posted the same way.

**Shown in use cases:** MFG-06, AI-01

### D03 · Purchase order processing — ✅ Solved today

**The problem:** Orders arrive as EDI, XML, PDF and Excel and must be turned into ERP sales orders.

**Parley today:** XML, JSON, CSV and Excel purchase orders are mapped into ERP sales orders with validation, duplicate checks and calculated line and order totals. EDI orders (X12 850, EDIFACT ORDERS, TRADACOMS ORDERS) are read and mapped the same way, and so are PDF orders, including scanned ones read through OCR.

**Shown in use cases:** RET-15, RET-17, SAS-05, RET-18, AI-02

## Retail

### R01 · Product catalogue syndication — ✅ Solved today

**The problem:** Each marketplace (Shopee, Lazada, Amazon, TikTok Shop, Shopify) needs different product fields.

**Parley today:** One internal catalogue is transformed into each marketplace's product format, including category codes, status rules and image lists, with no code. Listings are sent to each marketplace API over HTTPS with OAuth2, with retries, and the marketplace's reply is kept with the message.

**Shown in use cases:** RET-01, RET-02, RET-03, RET-04, RET-05, RET-06

### R02 · Inventory synchronisation — ✅ Solved today

**The problem:** Slow or inconsistent stock updates cause overselling and stock mismatches.

**Parley today:** Stock updates are transformed and delivered in real time over HTTP or message queues, with automatic retries and alerts when deliveries fail. Parley calculates available stock (on hand minus reserved). One stock update is routed to every channel in a single flow, split by item and filtered by channel, with each channel's delivery tracked and repairable on its own.

**Shown in use cases:** RET-07, RET-08, RET-09, LOG-07

### R03 · Price synchronisation — ✅ Solved today

**The problem:** Prices must be converted between currencies, tax-inclusive and tax-exclusive formats, and rounded per channel.

**Parley today:** Price lists and promotions with start and end dates are synchronised between ERP, shop and marketplaces, converted into each market's currency with the FX rate valid on the price's start date, switched between tax-inclusive and tax-exclusive prices with the tax rate valid on that date, and rounded by each channel's rule. Exact decimal arithmetic, so totals always reconcile.

**Shown in use cases:** RET-12, RET-13, RET-11, RET-14

## Banking and finance

### B01 · SWIFT message conversion (MT to MX / ISO 20022) — ✅ Solved today

**The problem:** Banks worldwide are migrating from SWIFT MT to ISO 20022 while legacy systems still produce MT.

**Parley today:** Ready-made conversions MT103 → pacs.008, pacs.008 → MT103 and MT940 → camt.053, plus pain.001, pain.002 and camt.053 flows, checked against the bank's own usage guidelines and validated against the bank's XSDs before go-live.

**Still missing:** More message types (e.g. camt.053 → MT940, status messages). → roadmap item 8

**Shown in use cases:** BNK-01, BNK-02, BNK-15

### B02 · Regulatory reporting — ✅ Solved today

**The problem:** Each regulator wants its own XML, CSV or XBRL format, and conversions are error-prone.

**Parley today:** Internal data is mapped to the regulator's XML or CSV format, validated against the regulator's schema, signed off and archived with a full audit trail. Excel returns are read directly. XBRL instances are produced with one element per taxonomy concept, namespaces, contexts and units, and validated against the regulator's schemas held in the format directory.

**Shown in use cases:** BNK-04, BNK-05, BNK-06

## Healthcare

### H01 · Hospitals cannot exchange data — ✅ Solved today

**The problem:** Hospitals, clinics, labs and insurers use HL7 v2, FHIR, XML and JSON, so Hospital A cannot talk to Hospital B.

**Parley today:** FHIR, XML and JSON exchanges between hospitals, clinics, labs, devices and insurers, with validation against the hospital's FHIR profiles, code mapping through the hospital's own code maps held as reference tables (ICD-9 to ICD-10, local codes to SNOMED CT), and claim charges from the tariff table. HL7 v2 messages (ADT, ORU and others) are read and written, with components, repetitions and escape sequences, so HL7 v2 systems exchange data with FHIR systems. Patients are matched across hospitals through the master patient index (name and birth date, typos tolerated), so Hospital B receives its own record number.

**Shown in use cases:** HLT-01, HLT-02, HLT-03, HLT-09, HLT-10, HLT-11, HLT-16, HLT-17

## Logistics

### L01 · Carriers use different standards — ✅ Solved today

**The problem:** DHL, FedEx, UPS and local carriers each need their own format for bookings, labels, customs forms, bills of lading and ASNs.

**Parley today:** One shipment record is transformed into each carrier's booking format; customs declarations, bills of lading, ASNs and tracking events are converted and normalised. EDI ASNs (856, DESADV) are read and written. Tracking events from every carrier run through one flow, with each carrier's codes in a reference table. Bookings are sent to each carrier's API with OAuth2; the carrier's reply, including the label, is kept with the message and transformed back for the caller. Every carrier's tracking feed can be merged into one daily performance report (shipments, on-time share, transit hours and cost per carrier).

**Shown in use cases:** LOG-02, LOG-03, LOG-04, LOG-09, LOG-10, LOG-11, LOG-14, LOG-20

## Common technical pain points

### T01 · Schema mismatch (missing or renamed fields) — ✅ Solved today

**The problem:** "name" in one system is "firstName" in another; required fields are missing.

**Parley today:** Field mapping with defaults, required-field checks, smart suggestions and schema validation. A business glossary gives fields one business term ("Dbtr.Nm", "CustomerName" and "ClientName" are all "Customer legal name"), shown in specifications, lineage and where-used, and Parley flags a field the sender has stopped sending before it causes failures.

**Shown in use cases:** AI-06, HLT-15

### T02 · Data type mismatch — ✅ Solved today

**The problem:** One system sends 12345, the other expects "12345".

**Parley today:** Type conversions (text, whole number, decimal, true/false), fixed decimals and padding.

**Shown in use cases:** RET-02, BNK-02

### T03 · Invalid data (e.g. 31/02/2026) — ✅ Solved today

**The problem:** Impossible dates and bad values travel through to downstream systems.

**Parley today:** Business rules reject invalid dates, amounts, currencies, IBANs, BICs and IFSC codes, with schema validation on input and output; the sender gets a clear error and the message is kept for repair. Before go-live, Parley generates valid test messages and messages that each break one rule from the format definition, and shows which bad ones an integration would still let through.

**Shown in use cases:** BNK-03, HLT-15

### T04 · Character encoding issues — ✅ Solved today

**The problem:** UTF-8, UTF-16, ASCII and Windows (ANSI) files corrupt names and addresses in multinational businesses.

**Parley today:** Any input character set: the sender's declared charset is honoured, or Parley detects it (UTF-8, UTF-16, or a list of likely encodings such as GB18030, Big5, Windows-874, Windows-1256, Windows-1253), or it is configured. Text is kept in one Unicode form, so the same name written two ways is the same name, and lengths are counted in characters, bytes or screen columns without splitting Thai or Arabic letters. Output in the character set the receiver needs, for CSV, text, EDI, HL7 and XML files: a character the receiver's character set doesn't have is reported with its line, or replaced by "?" if you choose; for SWIFT MT and other restricted sets the message stops with a suggested spelling, and the confirmed spelling is remembered for next time.

### T05 · Very large files (5–100 GB) — 🟡 Partly solved

**The problem:** Transformation engines run out of memory or time on very large files.

**Parley today:** Very large CSV, text, fixed-width, JSON-lines and XML files are read record by record in chunks, so memory stays flat whatever the size. After each chunk a checkpoint is saved: a file that stops resumes from its last good chunk, not from the start. Bad records are set aside in an error report, record counts and control totals are reconciled before anything is delivered, and files are kept encrypted on a shared disk or in S3-compatible storage. Every setting (chunk size, bad-record limit, delivery) can be changed per integration.

**Still missing:** Throughput is measured so far on files up to 1 GB. Published timings for 5, 20 and 100 GB files are still to come. → roadmap item 20

**What is coming:**
- Publish measured throughput for 5, 20 and 100 GB files on a standard instance.

### T06 · Duplicate records — ✅ Solved today

**The problem:** The same order or payment is processed twice; duplicate customers pile up.

**Parley today:** Duplicate detection on key fields within a time window (reject or flag), with operator overrides recorded. Near-duplicates are caught too: names and addresses are compared by similarity ("NORTHWIND TRADING PTE. LTD., 1 Orchard Rd" is the same as "Northwind Trading Pte Ltd, 1 Orchard Road"), and duplicate records across systems are matched and merged into golden records.

**Shown in use cases:** SAS-10

### T07 · Error handling, retries and visibility — ✅ Solved today

**The problem:** Most integrations fail silently because there is no retry, no visibility and no audit trail.

**Parley today:** Automatic retries with back-off, a dead-letter queue, bulk resend, four-eyes repair of failed messages, a dashboard and calendar of every message, e-mail / Teams / Slack alerts, and a tamper-evident audit log. Failures are grouped by cause with a likely reason and a suggested fix ("6 failed: codes the branch table doesn't have yet: 999, 777"), and a group that failed at delivery is resent in one step. Each integration shows where its time goes, stage by stage (mapping, lookups, partner response, retries), and what got slower; a monthly health report lists idle integrations, unused tables, old format versions, near-duplicate mappings and configurations without a signed specification. Parley also feeds the monitoring tools you already run: Prometheus metrics (messages, failures, time per stage, background jobs), JSON logs carrying each message's id, and traces that follow a message from the sending system through Parley to the target. Messages that expect a reply (a payment file and its status report, an order and its confirmation) are linked to it when it comes; a reply that doesn't come in time, or a rejection, raises an alert instead of going unnoticed. When one message updates several systems and one of them refuses it, the systems already updated are undone (e.g. the ERP order is cancelled when the warehouse can't fulfil it).

**Shown in use cases:** BNK-21, RET-21

### T08 · Integration changes outside the team's version control — 🟡 Partly solved

**The problem:** Integration logic changes in a vendor's screen while the bank's engineers review everything else as pull requests in Git, so nobody sees the integration change next to the code, and audits have two histories.

**Parley today:** Parley keeps every integration in your own Git repository (GitHub, GitLab, Azure DevOps or Bitbucket). Each change is a pull request, whether it was made in Parley or in Git; Parley posts on it what the change breaks and how it behaved on recent real messages, and fails the check when it breaks something. A merged pull request goes live when its reviewer is a Parley user allowed to approve, so the review in Git is the four-eyes approval, recorded with the commit. Reference tables, format definitions, signed specifications and the business glossary are written to the same repository.

**Still missing:** Promotion from test to production through Git branches, with its own checks. → roadmap item 27

### T09 · Names and text in other scripts lost or garbled — ✅ Solved today

**The problem:** Customer names, addresses and remittance text arrive in Thai, Arabic, Chinese, Greek or accented French and come out as question marks, boxes or cut-off letters, or are refused by SWIFT after they left.

**Parley today:** Parley reads each message in its own encoding, keeps every character, counts lengths the way legacy files do, and reads numbers and dates written in local digits, month names and the Thai Buddhist calendar. When a target such as SWIFT MT can only carry Latin letters, the message stops with a suggested spelling (张伟 → Zhang Wei); the operator's confirmed spelling is remembered for next time. Duplicates and customer matching work in every script and across scripts, field names in these languages get mapping suggestions, scanned documents are read in all five, generated documents show every script, and the screens can be shown in French, Thai, Greek, Arabic or Chinese.

### T10 · Integration problems found late, worked by hand and tracked outside the tool — ✅ Solved today

**The problem:** Failed transactions, partner changes and broken connections surface as scattered alerts or customer complaints; operators retype them into Jira or ServiceNow, hunt for where it happened and guess the fix.

**Parley today:** Parley logs every problem as an incident with its own number, linked to the exact message, integration or check where it happened, with the likely cause and fix. Envoy proposes the fix after checking it will work, and a person confirms it; the incident closes itself once the problem is gone. Customers keep incidents in Parley or have them raised in Jira, ServiceNow or another tool automatically, and the fatal and critical ones they choose posted to the right Microsoft Teams channel, without sending any transaction data.

## Roadmap items that close the gaps

| Roadmap item | Problems it helps |
|---|---|
| 8 | B01 |
| 17 | D01 |
| 20 | T05 |
| 27 | T08 |
| 34 | P11 |
