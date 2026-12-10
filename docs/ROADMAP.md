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

---

## E. Run anywhere, simple price

### 9. Deployment options ⬜
- [ ] Helm chart for Kubernetes and an on-premise installation guide
- [ ] Air-gapped install (no internet needed)
- [ ] Oracle Database support (alongside PostgreSQL)
- [ ] Data-residency note for regulated customers

### 10. Packaging and licensing ⬜
- [ ] Editions (e.g. Starter, Business, Enterprise) with a flat price per environment
- [ ] Licence key and usage reporting
- [ ] Published benchmark: messages per second per instance (Python now, Java later)

---

## F. Platform

### 11. Move to Spring Boot ⬜ (agreed: after the product is complete in Python)
- [ ] Java 21 + Spring Boot 3, same YAML configs, REST API, UI and database tables
- [ ] Pass the existing API tests against the Java version
- [ ] IBM MQ connector (JMS), Saxon for XSLT

### 12. Multi-tenancy ⬜
- [ ] Separate customers or business units: users, integrations and messages per tenant

---

## G. Go to market

### 13. Brand and pitch ⬜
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
