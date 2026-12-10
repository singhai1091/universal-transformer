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

### 1. Spec tied to the running config ✅ (base) → 🟡 (finish)
**Why it stands out:** competitors keep specifications in Word documents and email; we tie the
signed-off spec to the exact config by its fingerprint.
- [x] Spec generated from config, sign-off by chosen reviewers, PDF and Word export
- [x] Optional rule: config can't go live without a signed-off spec for exactly that config
- [ ] Show the signed spec version on each live integration ("Running: v3, signed 10 Dec by Priya, Ben")
- [ ] Warning badge when the running config has no matching signed spec
- [ ] One-click **audit pack** per integration: spec PDF, approvals, version history, sign-offs (ZIP)

**Done when:** an auditor can open any live integration and see, in one place, who specified,
signed, approved and deployed exactly what is running.

### 2. Four-eyes on message repair ⬜
**Why it stands out:** editing and resending a failed payment is the riskiest daily operation in a bank.
- [ ] Setting: "Edited messages need approval before resend" (per integration)
- [ ] Repair request with before/after diff, approved by a second person
- [ ] Original, edit and approval kept in the message timeline

**Done when:** an operator's edited payment cannot leave Parley without a second person's approval.

### 3. Compliance basics ⬜
- [ ] Tamper-evident audit log (hash-chained) of every security and config event, exportable
- [ ] Data retention per integration (e.g. delete payloads after 90 days, keep metadata)
- [ ] Single sign-on (SAML / OpenID Connect) with role mapping from the bank's directory

---

## B. Start from what teams already have (speed)

### 4. Smarter mapping ⬜
**Why it stands out:** today's matching is by name; bank fields often have unrelated names.
- [ ] AI-suggested mappings for unmatched fields, with a reason shown ("Dbtr/Nm = debtor name in ISO 20022")
- [ ] Learn from approved mappings: suggestions improve with every integration
- [ ] Explain every rule in plain words in the spec (already done for rules; extend to AI suggestions)

### 5. More starting points ⬜
- [ ] Import XSD and JSON Schema as source/target definitions (no sample needed)
- [ ] Multi-sheet mapping workbooks (one sheet per message type)
- [ ] Export a config back to a mapping spreadsheet for business review

**Done when:** a typical bank mapping workbook becomes a tested, spec'd integration in under an hour.

---

## C. Built for operations teams

### 6. Operations console ⬜
- [ ] Failed-message queue with bulk resend (respecting four-eyes)
- [ ] Alerts by email / Microsoft Teams / Slack on failure spikes or stuck queues
- [ ] Dashboards: volume, success rate, latency per integration and per partner
- [ ] Dead-letter queue and scheduled automatic retries

### 7. Validation and safety ⬜
- [ ] Validate input and output against XSD / JSON Schema per integration
- [ ] Business rules (e.g. amount > 0, currency in list, IBAN/account format checks)
- [ ] Duplicate detection by reference within a time window

---

## D. Regional focus (India and Southeast Asia)

### 8. Format packs ⬜
**Why it stands out:** large vendors are generalists; specialists focus on SWIFT and the big markets.
- [ ] ISO 20022 starter pack: pain.001, pain.002, pacs.008, pacs.002, camt.053, camt.054 templates with validation
- [ ] SWIFT MT ↔ MX (MT103 ↔ pacs.008, MT940 ↔ camt.053)
- [ ] Singapore: FAST and MEPS+ message templates
- [ ] India: NEFT / RTGS (ISO 20022) and common UPI-related formats
- [ ] Each pack ships with sample files, a ready mapping and a pre-written spec
- [ ] Packs feed the format directory (item 9)

### 9. Format directory with gap analysis, fully offline ⬜
**Why it stands out:** banks juggle many standards (ISO 20022, CBPR+, MEPS+, FAST, SWIFT MT,
NEFT/RTGS, NACHA…). Parley keeps them in one local library, shows how the bank's own format differs
from each standard, and writes the spec for the gap. Nothing leaves the bank's environment.

- [ ] **Format directory**: a browsable library of message formats inside Parley. Each entry has the
      message type and version, every field with its path, data type, length, whether it's mandatory,
      allowed codes and a description. Searchable by standard, message type and field
- [ ] **Bundled starter content** shipped with the installer (for example the ISO 20022 base messages:
      pain.001, pacs.008, pacs.002, camt.053), stored locally
- [ ] **Bring your own standards**: import the definitions a bank already holds or is licensed for
      (XSD files, usage-guideline exports such as CBPR+ or MEPS+ specs, MT field specs, or a spreadsheet),
      so the directory grows with the bank's own library
- [ ] **Compare**: the user uploads their existing format (sample file, XSD or mapping sheet) and picks a
      directory format. Parley shows a side-by-side gap report:
      - fields that match (with the suggested mapping)
      - mandatory standard fields the bank's format is missing
      - fields the bank sends that the standard has no place for
      - type, length and code-list conflicts (e.g. name longer than 140 characters, currency not ISO 4217)
- [ ] **Generate a spec** from the comparison: gap analysis, proposed mapping, open points; it goes through
      the existing sign-off flow and exports to PDF/Word
- [ ] **One click to an integration**: turn the proposed mapping into a config (then normal maker–checker)
- [ ] **Offline by design**: no calls to the internet at any point; directory updates come as signed
      offline packages the bank imports itself; versioned so older formats stay available
- [ ] **Licensing check** before shipping content: confirm which standards we may bundle (ISO 20022
      base schemas are published openly by ISO; SWIFT MT/CBPR+ usage guidelines and scheme specs such
      as MEPS+ may need the bank's own licence or membership, in which case the bank imports them)

**Done when:** a bank analyst can upload their legacy payment file, compare it against, say,
CBPR+ pacs.008 from the local directory, and get a signed-off gap-analysis spec and a draft
integration, without the machine ever connecting to the internet.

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
