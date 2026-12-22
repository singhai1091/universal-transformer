# Parley format catalogue

Generated 2026-12-23 by `python test-automation/run.py formats report`. Do not edit by hand.

**16 formats**, **33 runnable examples**: 33 passed, 0 failed.

| Format | Family | Read | Write | Examples |
|---|---|:-:|:-:|---|
| JSON | Data formats | ✔ | ✔ | [FMT-JSON-01](../formats/json/examples/01-reshape-a-json-order-for-another-api/usecase.yaml), [FMT-JSON-02](../formats/json/examples/02-json-list-as-the-whole-output-json-patch/usecase.yaml) |
| XML | Data formats | ✔ | ✔ | [FMT-XML-01](../formats/xml/examples/01-xml-with-attributes-and-namespaces-to-json/usecase.yaml), [FMT-XML-02](../formats/xml/examples/02-json-to-namespaced-xml-iso-20022-style/usecase.yaml), [FMT-XML-03](../formats/xml/examples/03-xbrl-instance-with-element-names-from-data/usecase.yaml), [FMT-XML-04](../formats/xml/examples/04-xml-to-xml-with-xslt/usecase.yaml) |
| CSV and delimited text | Data formats | ✔ | ✔ | [FMT-CSV-01](../formats/csv/examples/01-semicolon-csv-with-decimal-commas-to-json/usecase.yaml), [FMT-CSV-02](../formats/csv/examples/02-windows-1252-csv-with-accented-names/usecase.yaml), [FMT-CSV-03](../formats/csv/examples/03-json-to-csv-with-a-fixed-column-order/usecase.yaml), [FMT-CSV-04](../formats/csv/examples/04-json-to-a-windows-1252-csv-for-an-older-system/usecase.yaml) |
| YAML | Data formats | ✔ | ✔ | [FMT-YAML-01](../formats/yaml/examples/01-yaml-settings-to-json-and-back/usecase.yaml) |
| Excel workbook (.xlsx) | Office | ✔ | — | [FMT-XLSX-01](../formats/xlsx/examples/01-excel-purchase-order-sheet-to-json/usecase.yaml) |
| Fixed-width flat files | Text formats | ✔ | ✔ | [FMT-FIXED-01](../formats/fixed_width/examples/01-fixed-width-payroll-file-to-json/usecase.yaml), [FMT-FIXED-02](../formats/fixed_width/examples/02-json-to-a-fixed-width-file/usecase.yaml) |
| Key=value text and logs | Text formats | ✔ | ✔ | [FMT-KV-01](../formats/key_value/examples/01-machine-log-to-json-event/usecase.yaml), [FMT-KV-02](../formats/key_value/examples/02-json-settings-to-a-key-value-file/usecase.yaml) |
| SWIFT MT (FIN tag:value) | Banking | ✔ | ✔ | [FMT-MT-01](../formats/swift_mt/examples/01-mt103-to-json/usecase.yaml), [FMT-MT-02](../formats/swift_mt/examples/02-json-payment-to-mt103/usecase.yaml) |
| ANSI X12 EDI | EDI | ✔ | ✔ | [FMT-X12-01](../formats/x12/examples/01-x12-850-purchase-order-to-json/usecase.yaml), [FMT-X12-02](../formats/x12/examples/02-json-shipment-to-x12-856-ship-notice/usecase.yaml) |
| UN/EDIFACT | EDI | ✔ | ✔ | [FMT-EDIFACT-01](../formats/edifact/examples/01-edifact-orders-to-json/usecase.yaml), [FMT-EDIFACT-02](../formats/edifact/examples/02-json-despatch-to-edifact-desadv/usecase.yaml) |
| TRADACOMS | EDI | ✔ | ✔ | [FMT-TRADACOMS-01](../formats/tradacoms/examples/01-tradacoms-orders-to-json/usecase.yaml), [FMT-TRADACOMS-02](../formats/tradacoms/examples/02-json-invoice-lines-to-tradacoms/usecase.yaml) |
| HL7 v2 | Healthcare | ✔ | ✔ | [FMT-HL7-01](../formats/hl7/examples/01-hl7-oru-lab-results-to-fhir-observations/usecase.yaml), [FMT-HL7-02](../formats/hl7/examples/02-json-admission-to-hl7-adt-a01/usecase.yaml) |
| Mainframe files (EBCDIC, COBOL copybook) | Mainframe | ✔ | ✔ | [FMT-COBOL-01](../formats/cobol/examples/01-ebcdic-account-file-to-json/usecase.yaml), [FMT-COBOL-02](../formats/cobol/examples/02-json-to-an-ascii-mainframe-file/usecase.yaml) |
| Word documents (.docx) | Documents | ✔ | — | [FMT-DOCX-01](../formats/docx/examples/01-purchase-contract-to-json/usecase.yaml) |
| Images (PNG, JPEG, TIFF) | Documents | ✔ | — | [FMT-IMAGE-01](../formats/image/examples/01-delivery-note-photo-to-json/usecase.yaml) |
| PDF and scanned documents | Documents | ✔ | — | [FMT-PDF-01](../formats/pdf/examples/01-supplier-invoice-pdf-to-json/usecase.yaml), [FMT-PDF-02](../formats/pdf/examples/02-scanned-invoice-through-ocr/usecase.yaml), [FMT-PDF-03](../formats/pdf/examples/03-bank-statement-pdf-to-csv/usecase.yaml) |

## JSON

APIs, web services and modern applications. Any JSON shape in, any JSON shape out, including a list as the whole document.

- Objects, lists, numbers, true/false and null are kept as they are.
- `unwrap` makes a list the whole output (e.g. JSON Patch); `name_from` builds keys from data.

### FMT-JSON-01 · Reshape a JSON order for another API (Read and write) ✔

A nested order is renamed and reshaped for a different API, with a calculated total.

Shows: renaming and nesting; repeating items; calculated amounts

Files: `test-automation/formats/json/examples/01-reshape-a-json-order-for-another-api/`

### FMT-JSON-02 · JSON list as the whole output (JSON Patch) (Write) ✔

An issue becomes the JSON Patch list an API expects.

Shows: a list as the root (unwrap)

Files: `test-automation/formats/json/examples/02-json-list-as-the-whole-output-json-patch/`

## XML

ISO 20022, government and regulatory returns, ERP IDoc-XML, e-invoices. Attributes, namespaces, XSD validation and XSLT.

| Option | Meaning |
|---|---|
| `namespace` | default namespace of the output (e.g. an ISO 20022 message) |
| `namespaces` | prefixes for the output, e.g. {xbrli: http://www.xbrl.org/2003/instance} |
| `root` | root element name when the mapping doesn't give one |
| `strip_namespaces` | reading: drop namespaces so paths stay short (default true) |
| `encoding` | writing: character set named in the XML declaration and used for the bytes sent (default UTF-8) |

- Attributes are written @name, text with mixed content #text.
- XSD validation of input and output; XSLT before or after the mapping.

### FMT-XML-01 · XML with attributes and namespaces to JSON (Read) ✔

An ERP delivery (namespaced XML with attributes) becomes JSON.

Shows: attributes and text; namespaces; repeating elements

Files: `test-automation/formats/xml/examples/01-xml-with-attributes-and-namespaces-to-json/`

### FMT-XML-02 · JSON to namespaced XML (ISO 20022 style) (Write) ✔

A payment request becomes XML in the target namespace.

Shows: default namespace; attributes; fixed decimals

Files: `test-automation/formats/xml/examples/02-json-to-namespaced-xml-iso-20022-style/`

### FMT-XML-03 · XBRL instance with element names from data (Write) ✔

Finance figures become XBRL facts named by taxonomy concept (fictional taxonomy).

Shows: element names from data (name_from); namespace prefixes

Files: `test-automation/formats/xml/examples/03-xbrl-instance-with-element-names-from-data/`

### FMT-XML-04 · XML to XML with XSLT (Read and write) ✔

A stylesheet you already have summarises orders; Parley runs it as part of the integration.

Shows: existing XSLT stylesheets reused

Files: `test-automation/formats/xml/examples/04-xml-to-xml-with-xslt/`

## CSV and delimited text

Spreadsheet exports, bank and ERP extracts, partner feeds. Any delimiter, header or no header, any character set.

| Option | Meaning |
|---|---|
| `delimiter` | separator, e.g. ; or | or tab (default ,) |
| `header` | first line holds the column names (default true) |
| `columns` | column names when there is no header line; writing: column order |
| `encoding` | character set, e.g. cp1252, iso-8859-1, shift_jis, utf-16. Reading: UTF-8 and UTF-16 are detected. Writing (target options): the file is sent in that character set |
| `encoding_errors` | writing: strict (default) stops at a character the character set lacks; replace writes ? instead |

- Rows are read as rows[*].<column>.

### FMT-CSV-01 · Semicolon CSV with decimal commas to JSON (Read) ✔

A European-style export (semicolons, decimal commas) becomes JSON with real numbers.

Shows: any delimiter; decimal comma

Files: `test-automation/formats/csv/examples/01-semicolon-csv-with-decimal-commas-to-json/`

### FMT-CSV-02 · Windows-1252 CSV with accented names (Read) ✔

An older system's export in the Windows character set keeps names like Müller and Gómez intact.

Shows: character sets other than UTF-8

Files: `test-automation/formats/csv/examples/02-windows-1252-csv-with-accented-names/`

### FMT-CSV-03 · JSON to CSV with a fixed column order (Write) ✔

Order lines become a CSV import file for a warehouse system.

Shows: header values repeated on every row; column order

Files: `test-automation/formats/csv/examples/03-json-to-csv-with-a-fixed-column-order/`

### FMT-CSV-04 · JSON to a Windows-1252 CSV for an older system (Write) ✔

Supplier payments go to an older ledger that only reads the Windows character set; names like Müller and Gómez and the euro sign arrive intact.

Shows: writing in the receiver's character set (target encoding); the file is sent byte for byte in Windows-1252, labelled charset=windows-1252

Files: `test-automation/formats/csv/examples/04-json-to-a-windows-1252-csv-for-an-older-system/`

## YAML

Configuration and DevOps files (Kubernetes, CI pipelines, application settings).

- Read and written like JSON.

### FMT-YAML-01 · YAML settings to JSON and back (Read and write) ✔

Application settings in YAML are read, adjusted and written as YAML.

Shows: lists and nested objects

Files: `test-automation/formats/yaml/examples/01-yaml-settings-to-json-and-back/`

## Excel workbook (.xlsx)

Supplier order sheets, finance returns and catalogues kept in Excel, read directly without saving as CSV.

| Option | Meaning |
|---|---|
| `sheet` | sheet name or number (default the first) |
| `header_row` | row with the column names (default 1) |
| `all_sheets` | read every sheet: sheets.<name>[*] |

- Formulas give their saved results; dates become ISO text.
- Writing Excel: use CSV, or the mapping-sheet export for specifications.

### FMT-XLSX-01 · Excel purchase order sheet to JSON (Read) ✔

A supplier's order sheet becomes JSON order lines with line values.

Shows: named sheet; dates and numbers; calculation

Files: `test-automation/formats/xlsx/examples/01-excel-purchase-order-sheet-to-json/`

## Fixed-width flat files

Bank, payroll and legacy system files where each field sits at a fixed position.

| Option | Meaning |
|---|---|
| `mode` | fixed_width (format txt) |
| `fields` | list of {name, start, length}; writing also align (left/right) and pad |
| `encoding` | writing: character set of the file sent, e.g. cp1252 or iso-8859-1 (default UTF-8) |

- Values are trimmed when read and padded when written.
- Mainframe files with packed decimals: see COBOL copybook.

### FMT-FIXED-01 · Fixed-width payroll file to JSON (Read) ✔

Salary lines at fixed positions become JSON payments.

Shows: fields by position; amounts in cents converted

Files: `test-automation/formats/fixed_width/examples/01-fixed-width-payroll-file-to-json/`

### FMT-FIXED-02 · JSON to a fixed-width file (Write) ✔

Payments become a fixed-width file for a legacy bank system, numbers right-aligned with zeros.

Shows: padding and alignment

Files: `test-automation/formats/fixed_width/examples/02-json-to-a-fixed-width-file/`

## Key=value text and logs

Configuration-style files, machine and application logs written as name=value lines.

| Option | Meaning |
|---|---|
| `mode` | key_value (format txt); lines reads each line as text |
| `separator` | between name and value (default =) |

- Use mode lines to keep each line as text (e.g. for regex extraction).

### FMT-KV-01 · Machine log to JSON event (Read) ✔

A machine's key=value alarm record becomes a JSON event.

Shows: name=value lines; date and number conversion

Files: `test-automation/formats/key_value/examples/01-machine-log-to-json-event/`

### FMT-KV-02 · JSON settings to a key=value file (Write) ✔

Connection settings for an older system are written as name=value lines.

Shows: name=value lines written

Files: `test-automation/formats/key_value/examples/02-json-settings-to-a-key-value-file/`

## SWIFT MT (FIN tag:value)

SWIFT MT messages (MT103, MT940, MT541…) read and written as generic tag:value syntax; field meanings come from your own definitions.

| Option | Meaning |
|---|---|
| `mode` | swift_mt (format txt) |
| `crlf` | writing: CR LF line ends |

- Parley ships no SWIFT standards content: confirm field use against your own usage guidelines.
- Ready-made MT103 ↔ pacs.008 and MT940 → camt.053 accelerators.

### FMT-MT-01 · MT103 to JSON (Read) ✔

A customer credit transfer becomes JSON; amount and date are split from field 32A.

Shows: blocks 1, 2 and 4; multi-line fields; composite field 32A

Files: `test-automation/formats/swift_mt/examples/01-mt103-to-json/`

### FMT-MT-02 · JSON payment to MT103 (Write) ✔

A payment from a treasury system becomes an MT103 with field 32A built from date, currency and amount.

Shows: blocks written; 32A built from three fields; decimal comma

Files: `test-automation/formats/swift_mt/examples/02-json-payment-to-mt103/`

## ANSI X12 EDI

North American B2B EDI: purchase orders (850), ship notices (856), invoices (810) and more.

| Option | Meaning |
|---|---|
| `loops` | segment groups, e.g. {PO1: [PID, PO4], N1: [N3, N4]} |
| `element_separator / segment_terminator / component_separator` | writing (defaults * ~ >) |
| `line_breaks` | writing: a line break after each segment (default true) |

- Elements are named by position (BEG03); trailers SE, GE, IEA and their counts are written automatically.
- Message definitions (which segments a partner uses) are yours, kept in the format directory.

### FMT-X12-01 · X12 850 purchase order to JSON (Read) ✔

A retailer's 850 becomes a JSON order with ship-to and line items.

Shows: envelope (ISA/GS/ST); loops; optional segments

Files: `test-automation/formats/x12/examples/01-x12-850-purchase-order-to-json/`

### FMT-X12-02 · JSON shipment to X12 856 ship notice (Write) ✔

A shipment becomes an 856 with hierarchical levels; trailers and counts are added.

Shows: envelope written from the mapping; SE/GE/IEA counts added; line loops

Files: `test-automation/formats/x12/examples/02-json-shipment-to-x12-856-ship-notice/`

## UN/EDIFACT

International B2B EDI: ORDERS, DESADV, INVOIC, DELFOR and others, including automotive and retail subsets.

| Option | Meaning |
|---|---|
| `loops` | segment groups, e.g. {LIN: [QTY, PRI, DTM]} |
| `una` | writing: include the UNA service string (default true) |
| `component_separator / element_separator / release_character / segment_terminator` | writing (defaults : + ? ') |

- Release character (?) handled both ways; UNT and UNZ counts written automatically.
- Composite elements are objects: QTY01.2 is the quantity.

### FMT-EDIFACT-01 · EDIFACT ORDERS to JSON (Read) ✔

A customer's ORDERS message becomes JSON order lines.

Shows: UNA service string; release character (?'); composites; loops

Files: `test-automation/formats/edifact/examples/01-edifact-orders-to-json/`

### FMT-EDIFACT-02 · JSON despatch to EDIFACT DESADV (Write) ✔

A despatch becomes DESADV; UNA, UNT and UNZ are written for you.

Shows: composites written from the mapping; UNT/UNZ counts

Files: `test-automation/formats/edifact/examples/02-json-despatch-to-edifact-desadv/`

## TRADACOMS

UK retail EDI used by grocery and high-street retailers: orders, invoices, delivery notifications.

| Option | Meaning |
|---|---|
| `loops` | segment groups if needed |

- MTR and END counts written automatically.
- Prices in pence are converted with a calculation.

### FMT-TRADACOMS-01 · TRADACOMS ORDERS to JSON (Read) ✔

A UK retailer's order becomes JSON; prices in pence become pounds.

Shows: STX envelope; repeated segments; pence to pounds

Files: `test-automation/formats/tradacoms/examples/01-tradacoms-orders-to-json/`

### FMT-TRADACOMS-02 · JSON invoice lines to TRADACOMS (Write) ✔

Invoice lines become a TRADACOMS transmission; MTR and END counts are added.

Shows: STX envelope written; pounds to pence; MTR/END counts

Files: `test-automation/formats/tradacoms/examples/02-json-invoice-lines-to-tradacoms/`

## HL7 v2

Hospital messages (ADT admissions, ORU lab results, ORM orders…) exchanged with FHIR systems, labs and insurers.

| Option | Meaning |
|---|---|
| `loops` | segment groups, e.g. {OBR: [OBX, NTE]} |
| `segment_terminator` | writing (default carriage return) |

- Fields are named PID_5; components PID_5.1; repetitions are lists; escape sequences handled both ways.
- FHIR is JSON or XML and works with those formats.

### FMT-HL7-01 · HL7 ORU lab results to FHIR Observations (Read) ✔

Lab results grouped by order (OBR with its OBX) become FHIR Observations.

Shows: OBR/OBX loops; components; FHIR output

Files: `test-automation/formats/hl7/examples/01-hl7-oru-lab-results-to-fhir-observations/`

### FMT-HL7-02 · JSON admission to HL7 ADT^A01 (Write) ✔

An admission from a booking system becomes an HL7 ADT message with escaping.

Shows: MSH written from the mapping; components; escape sequences (\F\)

Files: `test-automation/formats/hl7/examples/02-json-admission-to-hl7-adt-a01/`

## Mainframe files (EBCDIC, COBOL copybook)

Mainframe record files described by a COBOL copybook, in EBCDIC or ASCII, with packed and binary numbers.

| Option | Meaning |
|---|---|
| `copybook` | the COBOL record layout (kept in the integration, approved with it) |
| `encoding` | cp037 (default), cp500, cp1140… or ascii / latin-1 |
| `line_sequential` | one record per line (ASCII files with line breaks) |
| `numbers` | number (default) or string for exact decimal text |

- PIC X/9 with S and V, COMP-3, COMP/BINARY, zoned signs, OCCURS (DEPENDING ON), REDEFINES, FILLER.
- Binary files are stored, resent and delivered as bytes.

### FMT-COBOL-01 · EBCDIC account file to JSON (Read) ✔

Mainframe account records (packed balance, binary counter) become JSON for an API.

Shows: EBCDIC (cp037); packed decimal (COMP-3); binary (COMP); 88 levels ignored

Files: `test-automation/formats/cobol/examples/01-ebcdic-account-file-to-json/`

### FMT-COBOL-02 · JSON to an ASCII mainframe file (Write) ✔

Account updates are written as line-sequential records in the copybook layout.

Shows: written in the copybook layout; separate signs; line-sequential ASCII

Files: `test-automation/formats/cobol/examples/02-json-to-an-ascii-mainframe-file/`

## Word documents (.docx)

Contracts, forms and letters written in Word: paragraphs, tables, headers and footers read exactly (no OCR). Fields and line tables are taken by the same rules as PDF documents.

| Option | Meaning |
|---|---|
| `fields` | rules: after a label (same or next line), or a pattern (find); type text, number, amount, integer, date; required; default |
| `tables` | repeating lines: a row pattern with named parts; a Word table row is one line, cells joined by " | " |
| `ai` | optional: fields the rules can't find, from a model endpoint you name (env var); off unless set |

- The message is {fields, tables, grids, text, pages, extraction, document}; grids holds every Word table as rows of cells.
- Merged cells appear once. Headers come first and footers last in the text.
- Old .doc files must be saved as .docx.
- document_review in the integration holds uncertain documents for a person to check (Admin > Approvals > Documents).

### FMT-DOCX-01 · Purchase contract to JSON (Read) ✔

A framework purchase contract written in Word: header fields from paragraphs and the price list from a Word table.

Shows: paragraphs and a table read exactly; a table row as one line, cells joined by " | "; dates turned into ISO dates

Files: `test-automation/formats/docx/examples/01-purchase-contract-to-json/`

## Images (PNG, JPEG, TIFF)

Photos and scans of documents (delivery notes, receipts, forms) read by OCR, every page of a multi-page TIFF. Fields and line tables are taken by the same rules as PDF documents, and always checked by a person.

| Option | Meaning |
|---|---|
| `fields` | rules: after a label (same or next line), or a pattern (find); type text, number, amount, integer, date; required; default; page |
| `tables` | repeating lines: a row pattern with named parts, optional start and stop lines, types |
| `ocr_language` | Tesseract languages, e.g. eng+chi_sim |

- The message is {fields, tables, text, pages, extraction, document, image}; image gives the type and the number of pages.
- Every page is marked as OCR, so document_review (uncertain) shows each image to a person, the picture beside the fields.
- OCR may space out punctuation (BRG- 6204); allow for it in row patterns, as the example does.
- OCR needs the tesseract program on the server (included in the Docker image).

### FMT-IMAGE-01 · Delivery note photo to JSON (Read) ✔

A photographed delivery note read by OCR: header fields and the delivered lines.

Shows: PNG read by OCR; a row pattern that allows for OCR spacing; the image marked as OCR for review

Files: `test-automation/formats/image/examples/01-delivery-note-photo-to-json/`

## PDF and scanned documents

Invoices, statements and forms as PDF: text PDFs are read exactly, scanned pages through OCR. Fields and line tables are taken by rules; optional AI extraction for the rest.

| Option | Meaning |
|---|---|
| `fields` | rules: after a label (same or next line), or a pattern (find); type text, number, amount, integer, date; required; default; page |
| `tables` | repeating lines: a row pattern with named parts, optional start and stop lines, types |
| `ocr` | auto (default: pages without text), always, never |
| `ocr_language` | Tesseract languages, e.g. eng+chi_sim |
| `ai` | optional: fields the rules can't find, from a model endpoint you name (env var); off unless set |

- The message is {fields, tables, text, pages, extraction, document}; map it like any other source.
- Each field records where it came from (rule, ocr, ai, person) and its confidence.
- document_review in the integration holds uncertain documents for a person to check (Admin > Approvals > Documents).
- OCR needs the tesseract program on the server (included in the Docker image).
- The original PDF is kept with the message and can be opened from the review screen.

### FMT-PDF-01 · Supplier invoice PDF to JSON (Read) ✔

A supplier's text PDF invoice becomes a JSON invoice with header fields and line items.

Shows: label rules (same line and next line); pattern rules; amounts with thousands separators; dates to ISO; line-item table

Files: `test-automation/formats/pdf/examples/01-supplier-invoice-pdf-to-json/`

### FMT-PDF-02 · Scanned invoice through OCR (Read) ✔

A scanned invoice (an image, no text) read through OCR. Table lines OCR can't read are reported, not dropped silently.

Shows: image-only PDF; OCR (Tesseract); OCR pages recorded; unread table lines reported

Files: `test-automation/formats/pdf/examples/02-scanned-invoice-through-ocr/`

### FMT-PDF-03 · Bank statement PDF to CSV (Read) ✔

Statement lines with debit/credit markers become CSV rows for reconciliation.

Shows: optional columns; running balance; PDF to CSV

Files: `test-automation/formats/pdf/examples/03-bank-statement-pdf-to-csv/`
