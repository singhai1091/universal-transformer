# Industry problems and how Parley solves them (internal review)

Assessed 2026-12-10. Source: `docs/client/industry-problems.yaml`; regenerate with `python docs/client/build.py`. The client version (PDF / Word) leaves out roadmap item numbers.

**27 problems:** ✅ 21 solved today · 🟡 3 partly solved · ⬜ 2 planned · ➖ 1 out of scope

| ID | Problem | Status | Roadmap | Proof (use cases) |
|---|---|---|---|---|
| P01 | Different data formats | 🟡 Partly solved | 19, 17 | RET-01, RET-06, RET-10, BNK-02, BNK-17, MFG-09 |
| P02 | Legacy systems cannot talk to modern systems | ✅ Solved today | — | BNK-16, GOV-09, BNK-01, SAS-01, SAS-07 |
| P03 | EDI integration | ✅ Solved today | — | RET-17, MFG-05, LOG-09, LOG-19 |
| P04 | API incompatibility | ✅ Solved today | 17 | SAS-02, SAS-03, RET-19, AI-06 |
| P05 | Data trapped in PDFs | ⬜ Planned | 19, 17 | AI-01, AI-02, RET-18 |
| P06 | ERP integration challenges | ✅ Solved today | — | RET-15, LOG-05, LOG-06, MFG-01, MFG-11, BNK-13 |
| P07 | Multi-country standards | ✅ Solved today | — | RET-12, RET-13, BNK-11, RET-08, MFG-07, BNK-04 |
| P08 | Retail partner onboarding (one format, many retailers) | ✅ Solved today | — | RET-02, RET-03, RET-04, RET-11, RET-17 |
| P09 | Supplier integration at scale | ✅ Solved today | — | MFG-06, MFG-07, LOG-16, RET-10 |
| P10 | Master data synchronisation | ✅ Solved today | — | RET-05, RET-19, MFG-13, BNK-07, SAS-10 |
| D01 | Contract conversion | ➖ Out of scope | 17, 19 | AI-03 |
| D02 | Invoice processing | 🟡 Partly solved | 17, 19 | MFG-06, AI-01 |
| D03 | Purchase order processing | 🟡 Partly solved | 19, 17 | RET-15, RET-17, SAS-05, RET-18 |
| R01 | Product catalogue syndication | ✅ Solved today | — | RET-01, RET-02, RET-03, RET-04, RET-05, RET-06 |
| R02 | Inventory synchronisation | ✅ Solved today | — | RET-07, RET-08, RET-09, LOG-07 |
| R03 | Price synchronisation | ✅ Solved today | — | RET-12, RET-13, RET-11, RET-14 |
| B01 | SWIFT message conversion (MT to MX / ISO 20022) | ✅ Solved today | 8 | BNK-01, BNK-02, BNK-15 |
| B02 | Regulatory reporting | ✅ Solved today | — | BNK-04, BNK-05, BNK-06 |
| H01 | Hospitals cannot exchange data | ✅ Solved today | — | HLT-01, HLT-02, HLT-03, HLT-09, HLT-10, HLT-11, HLT-16, HLT-17 |
| L01 | Carriers use different standards | ✅ Solved today | — | LOG-02, LOG-03, LOG-04, LOG-09, LOG-10, LOG-11, LOG-14 |
| T01 | Schema mismatch (missing or renamed fields) | ✅ Solved today | — | AI-06, HLT-15 |
| T02 | Data type mismatch | ✅ Solved today | — | RET-02, BNK-02 |
| T03 | Invalid data (e.g. 31/02/2026) | ✅ Solved today | — | BNK-03, HLT-15 |
| T04 | Character encoding issues | ✅ Solved today | 19 | — |
| T05 | Very large files (5–100 GB) | ⬜ Planned | 20 | — |
| T06 | Duplicate records | ✅ Solved today | — | SAS-10 |
| T07 | Error handling, retries and visibility | ✅ Solved today | — | — |

## Major industry problems

### P01 · Different data formats — 🟡 Partly solved

**The problem:** Teams convert CSV, Excel, XML, JSON, EDI, flat files, PDF and proprietary formats by hand, which is slow and error-prone.

**Parley today:** Parley converts between JSON, XML, CSV (any delimiter), YAML, EDI (X12, EDIFACT, TRADACOMS), HL7 v2, fixed-width flat files, key=value text and SWIFT MT, with XSLT for complex XML. Any source can become any target through one configurable mapping, without code. Excel workbooks are read directly, both as messages and as mapping sheets.

**Still missing:** Every structured format is covered. The one thing still to come is reading PDF documents and scanned images directly. → roadmap item 19, 17

**How customers handle it today:** Most organisations already have a capture or OCR tool, or can ask the sender for the same data as an e-document. Parley takes that output (CSV, Excel, XML, JSON or EDI), validates it, maps it and delivers it with full audit, so the manual keying stops even before Parley reads PDFs itself.

**What is coming:**
- Read text-based PDFs (invoices, orders, statements, forms) directly.
- Read scanned documents and photos through OCR.
- Extract fields with an AI model where the layout differs by sender; the model runs where you approve (on your own servers if needed), and a person confirms the fields before the message continues.
- Extraction set-ups are versioned and approved like any integration, with the same audit trail.

**Shown in use cases:** RET-01, RET-06, RET-10, BNK-02, BNK-17, MFG-09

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

**Parley today:** No-code field mapping with renames, value transforms, lookups and defaults; smart mapping suggestions with the reason for each match; schema validation of input and output; every configuration versioned with maker-checker approval and a signed specification, so API changes are controlled and traceable.

**Still missing:** Automatically noticing when a partner changes its API and proposing the mapping update. → roadmap item 17

**Shown in use cases:** SAS-02, SAS-03, RET-19, AI-06

### P05 · Data trapped in PDFs — ⬜ Planned

**The problem:** Invoices, purchase orders, contracts and shipping documents arrive as PDFs and are keyed in by hand.

**Parley today:** Once data is extracted, Parley validates, maps and delivers it like any other message.

**Still missing:** Reading PDFs and scanned images directly (text extraction, OCR and AI field extraction, always reviewed by a person). → roadmap item 19, 17

**How customers handle it today:** Most organisations already have a capture or OCR tool, or can ask the sender for the same data as an e-document. Parley takes that output (CSV, Excel, XML, JSON or EDI), validates it, maps it and delivers it with full audit, so the manual keying stops even before Parley reads PDFs itself.

**What is coming:**
- Read text-based PDFs (invoices, orders, statements, forms) directly.
- Read scanned documents and photos through OCR.
- Extract fields with an AI model where the layout differs by sender; the model runs where you approve (on your own servers if needed), and a person confirms the fields before the message continues.
- Extraction set-ups are versioned and approved like any integration, with the same audit trail.

**Shown in use cases:** AI-01, AI-02, RET-18

### P06 · ERP integration challenges — ✅ Solved today

**The problem:** SAP, Oracle, Dynamics 365, NetSuite and Infor are configured differently at every customer, with different schemas, field names and export formats.

**Parley today:** Parley normalises ERP data through per-customer mappings (orders, deliveries, BOMs, invoices, journals) and starts from what the team has: sample files, the ERP's XSDs, or the mapping spreadsheet. Parley connects to ERPs through their standard interfaces: OData and REST APIs (sending, and pulling page by page), database tables and views (reading new rows by watermark, inserting or updating rows in one transaction), and file exchange folders (IDoc and flat files picked up and written). Connection secrets stay in environment variables, never in the configuration.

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

**Parley today:** Each supplier format is standardised into one internal format; new suppliers are set up from a sample file or spreadsheet in minutes, smart mapping learns from every approved mapping, and the format directory shows how a supplier's file differs from your standard. Supplier Excel workbooks are read directly as messages. EDI files from suppliers are read directly. Suppliers are onboarded in bulk from a partner template and a supplier list, each through approval. Supplier files sent by e-mail are collected from the mailbox (approved senders only) and processed.

**Shown in use cases:** MFG-06, MFG-07, LOG-16, RET-10

### P10 · Master data synchronisation — ✅ Solved today

**The problem:** Product catalogues, customer records, inventory and prices drift apart across systems, causing duplicates, wrong prices and stock mismatches.

**Parley today:** Consistent transformation of master data between systems with validation and duplicate detection on key fields, so the same record is not sent twice. Records from two systems are matched by similarity (names, addresses, phones, e-mails, dates; typos, word order, accents and company suffixes tolerated), with uncertain pairs in a review queue for a person to decide. Matched records become golden records by survivorship rules (which system wins, longest or newest value), and a cross-reference table (system id to golden id) is approved and then used by every mapping.

**Shown in use cases:** RET-05, RET-19, MFG-13, BNK-07, SAS-10

## Document problems

### D01 · Contract conversion — ➖ Out of scope

**The problem:** Legal teams convert contracts between PDF and Word and need key terms as structured data.

**Parley today:** Converting documents between PDF and Word is a job for document-management tools; Parley does not aim to replace them.

**Still missing:** Extracting key contract terms into structured data is planned with document understanding. → roadmap item 17, 19

**How customers handle it today:** Keep converting contracts with your document-management or e-signature tools. Where key terms are captured in a contract system, Parley moves them between systems like any other data.

**What is coming:**
- Extract key terms (parties, dates, amounts, renewal and notice periods) from contract PDFs with the same document reading, reviewed by a person.

**Shown in use cases:** AI-03

### D02 · Invoice processing — 🟡 Partly solved

**The problem:** Invoices arrive as PDFs, images and e-mails and are keyed into the ERP by hand.

**Parley today:** Structured e-invoices (XML, EDI, CSV, Excel) are validated and posted to the ERP, including invoices that arrive as e-mail attachments from approved senders.

**Still missing:** Every electronic invoice is handled today. Invoices that arrive only as PDF or paper scans still need a capture step before Parley. → roadmap item 17, 19

**How customers handle it today:** Ask suppliers to send e-invoices (Parley onboards them in bulk), or use your existing capture tool. Most organisations already have a capture or OCR tool, or can ask the sender for the same data as an e-document. Parley takes that output (CSV, Excel, XML, JSON or EDI), validates it, maps it and delivers it with full audit, so the manual keying stops even before Parley reads PDFs itself.

**What is coming:**
- Read text-based PDFs (invoices, orders, statements, forms) directly.
- Read scanned documents and photos through OCR.
- Extract fields with an AI model where the layout differs by sender; the model runs where you approve (on your own servers if needed), and a person confirms the fields before the message continues.
- Extraction set-ups are versioned and approved like any integration, with the same audit trail.

**Shown in use cases:** MFG-06, AI-01

### D03 · Purchase order processing — 🟡 Partly solved

**The problem:** Orders arrive as EDI, XML, PDF and Excel and must be turned into ERP sales orders.

**Parley today:** XML, JSON, CSV and Excel purchase orders are mapped into ERP sales orders with validation, duplicate checks and calculated line and order totals. EDI orders (X12 850, EDIFACT ORDERS, TRADACOMS ORDERS) are read and mapped the same way.

**Still missing:** Orders in EDI, XML, JSON, CSV and Excel are handled today. Orders that arrive only as PDF still need a capture step before Parley. → roadmap item 19, 17

**How customers handle it today:** Most organisations already have a capture or OCR tool, or can ask the sender for the same data as an e-document. Parley takes that output (CSV, Excel, XML, JSON or EDI), validates it, maps it and delivers it with full audit, so the manual keying stops even before Parley reads PDFs itself.

**What is coming:**
- Read text-based PDFs (invoices, orders, statements, forms) directly.
- Read scanned documents and photos through OCR.
- Extract fields with an AI model where the layout differs by sender; the model runs where you approve (on your own servers if needed), and a person confirms the fields before the message continues.
- Extraction set-ups are versioned and approved like any integration, with the same audit trail.

**Shown in use cases:** RET-15, RET-17, SAS-05, RET-18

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

**Parley today:** One shipment record is transformed into each carrier's booking format; customs declarations, bills of lading, ASNs and tracking events are converted and normalised. EDI ASNs (856, DESADV) are read and written. Tracking events from every carrier run through one flow, with each carrier's codes in a reference table. Bookings are sent to each carrier's API with OAuth2; the carrier's reply, including the label, is kept with the message and transformed back for the caller.

**Shown in use cases:** LOG-02, LOG-03, LOG-04, LOG-09, LOG-10, LOG-11, LOG-14

## Common technical pain points

### T01 · Schema mismatch (missing or renamed fields) — ✅ Solved today

**The problem:** "name" in one system is "firstName" in another; required fields are missing.

**Parley today:** Field mapping with defaults, required-field checks, smart suggestions and schema validation.

**Shown in use cases:** AI-06, HLT-15

### T02 · Data type mismatch — ✅ Solved today

**The problem:** One system sends 12345, the other expects "12345".

**Parley today:** Type conversions (text, whole number, decimal, true/false), fixed decimals and padding.

**Shown in use cases:** RET-02, BNK-02

### T03 · Invalid data (e.g. 31/02/2026) — ✅ Solved today

**The problem:** Impossible dates and bad values travel through to downstream systems.

**Parley today:** Business rules reject invalid dates, amounts, currencies, IBANs, BICs and IFSC codes, with schema validation on input and output; the sender gets a clear error and the message is kept for repair.

**Shown in use cases:** BNK-03, HLT-15

### T04 · Character encoding issues — ✅ Solved today

**The problem:** UTF-8, UTF-16, ASCII and Windows (ANSI) files corrupt names and addresses in multinational businesses.

**Parley today:** Any input character set (detected automatically for UTF-8 and UTF-16, or configured, e.g. Windows-1252, ISO-8859-1, Shift-JIS); XML output in the character set the receiver needs.

**Still missing:** Non-UTF-8 output for CSV and text files. → roadmap item 19

### T05 · Very large files (5–100 GB) — ⬜ Planned

**The problem:** Transformation engines run out of memory or time on very large files.

**Parley today:** Parley handles everyday message and batch sizes, with retries, repair and audit for every message. Database sources read new rows by watermark, so large tables are moved in manageable runs.

**Still missing:** Files of several gigabytes are not yet processed record by record. → roadmap item 20

**How customers handle it today:** Split very large files where they are produced or transferred (for example one file per day, region or branch), or move large tables through the database connector in runs. Each part is then a normal, fully tracked message.

**What is coming:**
- Process CSV, fixed-width, JSON-lines and repeating-XML files record by record, so memory stays flat whatever the size.
- Restart a failed large file from the last good chunk instead of from the start.
- Keep large payloads in object storage, with only a reference in the database.
- Publish measured throughput for 5, 20 and 100 GB files.

### T06 · Duplicate records — ✅ Solved today

**The problem:** The same order or payment is processed twice; duplicate customers pile up.

**Parley today:** Duplicate detection on key fields within a time window (reject or flag), with operator overrides recorded. Near-duplicates are caught too: names and addresses are compared by similarity ("NORTHWIND TRADING PTE. LTD., 1 Orchard Rd" is the same as "Northwind Trading Pte Ltd, 1 Orchard Road"), and duplicate records across systems are matched and merged into golden records.

**Shown in use cases:** SAS-10

### T07 · Error handling, retries and visibility — ✅ Solved today

**The problem:** Most integrations fail silently because there is no retry, no visibility and no audit trail.

**Parley today:** Automatic retries with back-off, a dead-letter queue, bulk resend, four-eyes repair of failed messages, a dashboard and calendar of every message, e-mail / Teams / Slack alerts, and a tamper-evident audit log.

## Roadmap items that close the gaps

| Roadmap item | Problems it helps |
|---|---|
| 8 | B01 |
| 17 | P01, P04, P05, D01, D02, D03 |
| 19 | P01, P05, D01, D02, D03, T04 |
| 20 | T05 |
