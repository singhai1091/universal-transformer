# Parley roadmap: how we stand out

**Where every system meets.**
Parley turns your mapping sheets and sample files into governed, signed-off integrations
in days, not months, at a price mid-size banks can afford.

Big platforms (MuleSoft, Boomi, Informatica, SAP, Microsoft, IBM) and banking specialists
(Volante, Trace Financial, Bottomline, IBM Sterling ITX) all transform formats. We don't
win on "any format to any format". We win on **governance, speed from real project
artefacts, operations, regional focus and price**.

We work through this list **one item at a time**. Each item says why it makes us stand
out and when it counts as done.

Status: ✅ done · 🟡 in progress · ⬜ not started

---

## A. "What's signed is what runs" (governance)

### 1. Spec tied to the running config ✅
**Why it stands out:** competitors keep specifications in Word documents and email; we tie the
signed-off spec to the exact config by its fingerprint.
- [x] Spec generated from config, sign-off by chosen reviewers, PDF and Word export
- [x] Optional rule: config can't go live without a signed-off spec for exactly that config
- [x] Show the signed spec version on each live integration ("Running: v3, signed 10 Dec by Priya, Ben")
- [x] Warning badge when the running config has no matching signed spec
- [x] One-click **audit pack** per integration: spec PDF, approvals, version history, sign-offs (ZIP)

**Done when:** an auditor can open any live integration and see, in one place, who specified,
signed, approved and deployed exactly what is running.

### 2. Four-eyes on message repair ✅
**Why it stands out:** editing and resending a failed payment is the riskiest daily operation in a bank.
- [x] Setting: "Edited messages need approval before resend" (per integration, or for all integrations)
- [x] Repair request with before/after diff, approved by a second person
- [x] Original, edit and approval kept in the message timeline

**Done when:** an operator's edited payment cannot leave Parley without a second person's approval.

### 3. Compliance basics ✅ (SAML left for later)
- [x] Tamper-evident audit log (hash-chained) of every security and config event, with search, chain verification and CSV/JSONL export
- [x] Data retention per integration or as a default (delete payloads after N days and keep metadata; delete whole messages after M days)
- [x] Single sign-on with OpenID Connect (Microsoft Entra ID / AD FS, Okta, Keycloak, Ping), roles mapped from directory groups on every sign-in
- [ ] SAML 2.0 single sign-on (left for later: the identity providers banks use support OpenID Connect)

---

## B. Start from what teams already have (speed)

### 4. Smarter mapping ✅
**Why it stands out:** today's matching is by name; bank fields often have unrelated names.
- [x] Smart suggestions for fields whose names don't match, with a reason shown ("Ustrd = remittance", "Dbtr.Nm = debtor name"): built-in ISO 20022 and banking glossary, meaning-based scoring, debtor/creditor and credit/debit conflict protection; runs fully offline (no external AI service)
- [x] Learn from approved mappings: suggestions improve with every integration
- [x] Explain every rule in plain words in the spec, including why a field was suggested
- [ ] Optional: plug in a bank-approved AI model (on-premise) for the remaining hard cases

### 5. More starting points ✅
- [x] Import XSD and JSON Schema as source/target definitions (no sample needed): mandatory flags, lengths, patterns, code lists, choices, repeating elements; XML output carries the schema namespace
- [x] Multi-sheet mapping workbooks (one sheet per message type), several rules per cell
- [x] Export a config back to a mapping spreadsheet (Excel/CSV, request and response sheets) that can be imported again

**Done when:** a typical bank mapping workbook becomes a tested, spec'd integration in under an hour.

---

## C. Built for operations teams

### 6. Operations console ✅
- [x] Failed-message queue with bulk resend (respecting four-eyes)
- [x] Alerts by email / Microsoft Teams / Slack on failure spikes or stuck queues
- [x] Dashboards: volume, success rate, latency per integration and per partner
- [x] Dead-letter queue and scheduled automatic retries

### 7. Validation and safety ✅
- [x] Validate input and output against XSD / JSON Schema per integration
- [x] Business rules (e.g. amount > 0, currency in list, IBAN/account format checks)
- [x] Duplicate detection by reference within a time window

---

## D. Regional focus (India and Southeast Asia)

### 8. Ready-made mappings ("accelerators") ✅ (regional scheme flows need the bank's guidelines)
**Why it stands out:** large vendors are generalists; specialists focus on SWIFT and the big markets.
These are **our own** mapping templates and specs, not standards content: they work on top of the
format definitions the customer uploads to the directory (item 9).
- [x] Common bank flows: legacy/proprietary → ISO 20022 payment initiation (JSON and CSV → pain.001), status (pain.002 → JSON) and statement (camt.053 → JSON ledger)
- [x] SWIFT MT ↔ MX style conversions: MT103 → pacs.008, pacs.008 → MT103, MT940 → camt.053 (generic MT tag:value codec; field use confirmed against the customer's own definitions)
- [ ] Regional flows for Singapore (FAST, MEPS+) and India (NEFT / RTGS, UPI-related): the schemes give their usage guidelines to member banks only. Path today: pain.001 / pacs.008 accelerator + the bank's uploaded guideline + Compare. Package them as accelerators with a pilot bank.
- [x] Each accelerator: our mapping, fictional sample files and a pre-written spec; checked against the customer's directory entry (paths, mandatory fields, sample output validated against their XSD) before a draft integration and spec are created
- [ ] Later: camt.053 → MT940, pain.002 / pacs.002 ↔ MT199-style status, structured addresses and UETR in MT ↔ MX

---

## D2. Format directory

### 9. Format directory with gap analysis, customer-owned and fully offline ✅
**Why it stands out:** banks and enterprises juggle many standards (ISO 20022, CBPR+, MEPS+, FAST,
SWIFT MT, NEFT/RTGS, NACHA, EDI, HL7…). Parley gives them one local library of the formats **they
already hold**, shows how their own format differs from each one, and writes the spec for the gap.
Nothing leaves their environment.

**Principle: the customer owns the directory.** Parley ships an **empty** directory plus the tools
to fill it. The bank (or any company, in any industry) uploads and maintains the format
definitions it has licences or memberships for. Parley uses them as they are. We never bundle,
download or update standards content ourselves. This keeps Parley industry-neutral, avoids
licensing issues, and stops us becoming the bottleneck for every standard in every industry.

- [x] **Format directory**: a browsable, searchable library inside Parley. Each entry records the
      standard, message type and version, and every field with its path, data type, length, whether it's
      mandatory, allowed codes and description
- [x] **Upload formats**: import the customer's own definitions: XSD files, JSON Schema, usage-guideline
      exports (e.g. CBPR+ or MEPS+ specs), MT field specs, or a spreadsheet in a simple template
      (usage-guideline and MT field specs go in through the spreadsheet template; ISO type names like
      Max35Text and multiplicities like [0..n] are understood)
- [x] **Maintain**: edit, version and retire entries; who uploaded what and when; older versions stay
      available for integrations that still use them
- [x] **Control**: managing the directory needs its own permission (e.g. `formats.manage`), and changes go
      through maker–checker like integrations
- [x] **Compare**: the user uploads their existing format (sample file, XSD or mapping sheet) and picks a
      directory format. Parley shows a side-by-side gap report:
      - fields that match (with the suggested mapping)
      - mandatory fields of the chosen format that their format is missing
      - fields they send that the chosen format has no place for
      - type, length and code-list conflicts (e.g. name longer than 140 characters, currency not ISO 4217)
- [x] **Generate a spec** from the comparison: gap analysis, proposed mapping, open points; it goes through
      the existing sign-off flow and exports to PDF/Word
- [x] **One click to an integration**: turn the proposed mapping into a config (then normal maker–checker)
- [x] **Offline by design**: no internet calls anywhere in this feature; works in air-gapped installs
- [x] **Directory export/import** between the customer's own environments (e.g. test → production)
- [x] For demos only: a few small **fictional** formats we write ourselves, clearly marked as samples

**Done when:** a bank uploads its own CBPR+ pacs.008 definition, an analyst compares their legacy
payment file against it, and gets a signed-off gap-analysis spec and a draft integration, with the
machine never connecting to the internet.

---

## E. Run anywhere, simple price

### 10. Deployment options ⬜
- [ ] Helm chart for Kubernetes and an on-premise installation guide
- [ ] Air-gapped install (no internet needed)
- [ ] Oracle Database support (alongside PostgreSQL)
- [ ] Data-residency note for regulated customers

### 11. Packaging and licensing ⬜
- [ ] Editions (e.g. Starter, Business, Enterprise) with a flat price per environment
- [ ] Licence key and usage reporting
- [ ] Published benchmark: messages per second per instance (Python now, Java later)

---

## F. Platform

### 12. Move to Spring Boot ⬜ (agreed: after the product is complete in Python)
- [ ] Java 21 + Spring Boot 3, same YAML configs, REST API, UI and database tables
- [ ] Pass the existing API tests against the Java version
- [ ] IBM MQ connector (JMS), Saxon for XSLT

### 13. Multi-tenancy ⬜
- [ ] Separate customers or business units: users, integrations and messages per tenant

---

## G. Go to market

### 14. Brand and pitch ⬜
- [x] Name: **Parley**, tagline "Where every system meets."
- [ ] Logo and favicon
- [ ] One-page website and a 2-minute demo video
- [ ] Pitch deck for mid-size banks, NBFCs and payment companies
- [ ] Check trademark and domain availability for "Parley" in Singapore and India
- [ ] First pilot customer

---

### Working agreement
- One item at a time, in the order we choose together.
- Each item ends with tests, a short demo and an update to this file.
