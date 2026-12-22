# Parley feature test report (internal)

Generated 23 Dec 2026 by `python test-automation/run.py features`. Parley 1.1.0; a Parley started for the run (fresh database); developer tests on SQLite.

**54 features:** ✅ 54 passed · ❌ 0 failed · ⬜ 0 not run. Tests: 926 passed, 0 failed, 3 skipped.

| ID | Area | Feature | Tests passed | Failed | Result |
|---|---|---|---:|---:|---|
| TR-01 | Transformation and formats | Any format to any format, without code | 15 | 0 | Passed |
| TR-02 | Transformation and formats | EDI and HL7 | 7 | 0 | Passed |
| TR-03 | Transformation and formats | Mainframe files and XBRL | 7 | 0 | Passed |
| TR-04 | Transformation and formats | PDF and scanned documents | 12 | 0 | Passed |
| TR-05 | Transformation and formats | Calculations and reference tables | 13 | 0 | Passed |
| TR-06 | Transformation and formats | Live lookups | 5 | 0 | Passed |
| TR-07 | Transformation and formats | Character sets | 9 | 0 | Passed |
| TR-08 | Transformation and formats | Validation and business rules | 6 | 0 | Passed |
| TR-09 | Transformation and formats | Duplicate and near-duplicate detection | 6 | 0 | Passed |
| BU-01 | Building integrations | Wizard, mapping sheets and smart mapping | 5 | 0 | Passed |
| BU-02 | Building integrations | Ready-made accelerators | 7 | 0 | Passed |
| BU-03 | Building integrations | Format directory and gap analysis | 5 | 0 | Passed |
| BU-04 | Building integrations | Envoy assistant | 19 | 0 | Passed |
| BU-05 | Building integrations | Partner templates and bulk onboarding | 7 | 0 | Passed |
| BU-06 | Building integrations | Test data generator | 6 | 0 | Passed |
| BU-07 | Building integrations | Business glossary | 1 | 0 | Passed |
| GO-01 | Governance and audit | Maker-checker and signed specifications | 2 | 0 | Passed |
| GO-02 | Governance and audit | Four-eyes repair of failed messages | 2 | 0 | Passed |
| GO-03 | Governance and audit | Tamper-evident audit log and retention | 4 | 0 | Passed |
| GO-04 | Governance and audit | Impact analysis | 7 | 0 | Passed |
| GO-05 | Governance and audit | Regression testing on real messages | 9 | 0 | Passed |
| GO-06 | Governance and audit | Continuous compliance check | 4 | 0 | Passed |
| GO-07 | Governance and audit | Regulatory evidence pack | 4 | 0 | Passed |
| GO-08 | Governance and audit | Data lineage | 4 | 0 | Passed |
| OR-01 | Orchestration | Routing, splitting and filtering | 7 | 0 | Passed |
| OR-02 | Orchestration | Merging many messages into one | 18 | 0 | Passed |
| OR-03 | Orchestration | Scheduled pick-ups and waiting for a reply | 13 | 0 | Passed |
| OR-04 | Orchestration | Steps in dependency order | 11 | 0 | Passed |
| OR-05 | Orchestration | Flow view | 6 | 0 | Passed |
| OR-06 | Orchestration | Undo when a later step fails | 9 | 0 | Passed |
| CO-01 | Connectors | APIs, queues, databases, folders and e-mail | 9 | 0 | Passed |
| CO-02 | Connectors | SFTP | 7 | 0 | Passed |
| CO-03 | Connectors | Client certificates (mutual TLS) | 10 | 0 | Passed |
| CO-04 | Connectors | Dependency map | 5 | 0 | Passed |
| OP-01 | Operations | Retries, dead letters, alerts and dashboards | 7 | 0 | Passed |
| OP-02 | Operations | SLA monitoring | 6 | 0 | Passed |
| OP-03 | Operations | Business dashboard | 3 | 0 | Passed |
| OP-04 | Operations | Step trace and failure clusters | 6 | 0 | Passed |
| OP-05 | Operations | Schema drift detection | 3 | 0 | Passed |
| OP-06 | Operations | Health report and stage timings | 4 | 0 | Passed |
| OP-07 | Operations | Record matching and golden records | 3 | 0 | Passed |
| OP-08 | Operations | Monitoring tools you already run | 6 | 0 | Passed |
| SE-01 | Security | Sign-in, roles and two-factor | 15 | 0 | Passed |
| SE-02 | Security | Protected fields | 16 | 0 | Passed |
| SE-03 | Security | Secrets managers | 7 | 0 | Passed |
| SE-04 | Security | Software bill of materials and offline install | 4 | 0 | Passed |
| SC-01 | Scale and deployment | Several instances on one database | 14 | 0 | Passed |
| SC-02 | Scale and deployment | Queue for peaks | 11 | 0 | Passed |
| SC-03 | Scale and deployment | Very large files | 23 | 0 | Passed |
| SC-04 | Scale and deployment | PostgreSQL, Oracle and SQL Server | 27 | 0 | Passed |
| UC-01 | Use cases and screens | The use-case library, end to end | 4 | 0 | Passed |
| UC-02 | Use cases and screens | Every screen | 2 | 0 | Passed |
| UC-03 | Use cases and screens | Demo data | 2 | 0 | Passed |
| UC-04 | Use cases and screens | About, release notes and branding | 6 | 0 | Passed |

## Tests no feature claims yet (0)

Add them to a feature in `test-automation/features/catalogue.yaml`.

