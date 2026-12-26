# Parley feature test report (internal)

Generated 26 Dec 2026 by `python test-automation/run.py features`. Parley 1.1.0; a Parley started for the run (fresh database); developer tests on SQLite.

**67 features:** ✅ 67 passed · ❌ 0 failed · ⬜ 0 not run. Tests: 1136 passed, 0 failed, 3 skipped.

| ID | Area | Feature | Tests passed | Failed | Result |
|---|---|---|---:|---:|---|
| TR-01 | Transformation and formats | Any format to any format, without code | 15 | 0 | Passed |
| TR-02 | Transformation and formats | EDI and HL7 | 7 | 0 | Passed |
| TR-03 | Transformation and formats | Mainframe files and XBRL | 7 | 0 | Passed |
| TR-04 | Transformation and formats | PDF, Word and image documents | 21 | 0 | Passed |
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
| OP-05c | Operations | Replays to a new system | 8 | 0 | Passed |
| OP-05d | Operations | Reconciliation and two-way sync | 10 | 0 | Passed |
| OP-05e | Operations | Run steps and change many integrations | 11 | 0 | Passed |
| OP-05f | Operations | AI agents (MCP) | 6 | 0 | Passed |
| OP-05g | Operations | One meaning across systems | 6 | 0 | Passed |
| OP-05h | Operations | Testing, Quality checks, Operations and Replays menus | 1 | 0 | Passed |
| OP-05i | Operations | Git integration | 2 | 0 | Passed |
| OP-05j | Operations | Data in French, Thai, Greek, Arabic and Chinese | 4 | 0 | Passed |
| OP-05k | Operations | Incidents with where, why, the fix and Jira / ServiceNow | 2 | 0 | Passed |
| OP-05l | Operations | Fatal and critical incidents posted in Microsoft Teams | 1 | 0 | Passed |
| OP-05m | Operations | A tidy Integrations screen: create and bulk actions in the menu, the rest under More | 1 | 0 | Passed |
| OP-05n | Operations | Runs only with a valid licence, checked offline | 2 | 0 | Passed |
| OP-05b | Operations | Partner API definitions watched | 9 | 0 | Passed |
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
| UC-01 | Use cases and screens | The use-case library, end to end | 10 | 0 | Passed |
| UC-02 | Use cases and screens | Every screen | 2 | 0 | Passed |
| UC-03 | Use cases and screens | Demo data | 2 | 0 | Passed |
| UC-04 | Use cases and screens | About, release notes and branding | 6 | 0 | Passed |

## Use-case library (134)

131 passed, 0 failed, 2 on the roadmap, 1 nothing to run, 0 not automated.

| ID | Use case | Engine | API | Result |
|---|---|---|---|---|
| RET-01 | Excel product catalogue → Shopify | passed | passed | passed |
| RET-02 | ERP product data → Amazon marketplace | passed | passed | passed |
| RET-03 | ERP product data → Lazada | passed | passed | passed |
| RET-04 | ERP product data → Shopee | passed | passed | passed |
| RET-05 | PIM → e-commerce platform | passed | passed | passed |
| RET-06 | CSV product feed → JSON product feed | passed | passed | passed |
| RET-07 | Warehouse inventory → marketplace stock update | passed | passed | passed |
| RET-08 | POS inventory → ERP inventory | passed | passed | passed |
| RET-09 | ERP inventory → Shopify | passed | passed | passed |
| RET-10 | Supplier stock feed → internal inventory | passed | passed | passed |
| RET-11 | ERP pricing → marketplace pricing | passed | passed | passed |
| RET-12 | Multi-currency price conversion | passed | passed | passed |
| RET-13 | Tax-inclusive → tax-exclusive price format | passed | passed | passed |
| RET-14 | Promotional pricing synchronisation | passed | passed | passed |
| RET-15 | Marketplace order → ERP sales order | passed | passed | passed |
| RET-16 | Website order → warehouse system | passed | passed | passed |
| RET-17 | EDI purchase order → internal ERP | passed | passed | passed |
| RET-18 | PDF purchase order → structured JSON | passed | passed | passed |
| RET-19 | CRM customer data → loyalty platform | passed | passed | passed |
| RET-20 | Retail customer data → marketing platform | passed | passed | passed |
| RET-21 | Order to ERP and warehouse, undone when the warehouse refuses | passed | passed | passed |
| BNK-01 | SWIFT MT103 → ISO 20022 pacs.008 | passed | passed | passed |
| BNK-02 | ISO 20022 pacs.008 → legacy banking format | passed | passed | passed |
| BNK-03 | Bank payment file → core banking system | passed | passed | passed |
| BNK-04 | Internal transaction data → regulatory XML | passed | passed | passed |
| BNK-05 | CSV reports → XBRL reporting | passed | passed | passed |
| BNK-06 | Excel financial reports → regulator format | passed | passed | passed |
| BNK-07 | CRM customer data → core banking | passed | passed | passed |
| BNK-08 | KYC forms → structured compliance data | passed | passed | passed |
| BNK-09 | PDF onboarding forms → compliance platform | passed | passed | passed |
| BNK-10 | Transaction logs → risk engine | passed | passed | passed |
| BNK-11 | Card system data → fraud system | passed | passed | passed |
| BNK-12 | AML alerts → investigation platform | passed | passed | passed |
| BNK-13 | Treasury data → ERP | passed | passed | passed |
| BNK-14 | FX data → risk system | passed | passed | passed |
| BNK-15 | Trade settlement messages → back office | passed | passed | passed |
| BNK-16 | Legacy mainframe → REST API | passed | passed | passed |
| BNK-17 | XML ↔ JSON banking systems | passed | passed | passed |
| BNK-18 | CSV ↔ core banking platform | passed | passed | passed |
| BNK-19 | Loan system ↔ CRM | passed | passed | passed |
| BNK-20 | Credit scoring system ↔ ERP | passed | passed | passed |
| BNK-21 | Payment status reports → matched to payment files | passed | passed | passed |
| HLT-01 | HL7 v2 → FHIR | passed | passed | passed |
| HLT-02 | FHIR → HL7 v2 | passed | passed | passed |
| HLT-03 | EMR → hospital information system | passed | passed | passed |
| HLT-04 | Laboratory results → EMR | passed | passed | passed |
| HLT-05 | Radiology reports → EMR | passed | passed | passed |
| HLT-06 | Registration forms → patient record | passed | passed | passed |
| HLT-07 | PDF medical record → structured data | passed | passed | passed |
| HLT-08 | Insurance claim form → hospital billing | passed | passed | passed |
| HLT-09 | Hospital A → Hospital B data exchange | passed | passed | passed |
| HLT-10 | Specialist clinic → hospital | passed | passed | passed |
| HLT-11 | Healthcare provider → insurer | passed | passed | passed |
| HLT-12 | Treatment records → insurance claims | passed | passed | passed |
| HLT-13 | Billing system → government submission | passed | passed | passed |
| HLT-14 | Insurance claims → ERP | passed | passed | passed |
| HLT-15 | HL7 validation | passed | passed | passed |
| HLT-16 | ICD coding conversion | passed | passed | passed |
| HLT-17 | SNOMED mapping | passed | passed | passed |
| HLT-18 | Clinical audit reports | passed | passed | passed |
| HLT-19 | Medical device data → EMR | passed | passed | passed |
| HLT-20 | IoT monitoring device → hospital dashboard | passed | passed | passed |
| LOG-01 | Transport order → carrier format | passed | passed | passed |
| LOG-02 | Shipment data → DHL | passed | passed | passed |
| LOG-03 | Shipment data → FedEx | passed | passed | passed |
| LOG-04 | Shipment data → UPS | passed | passed | passed |
| LOG-05 | WMS → ERP | passed | passed | passed |
| LOG-06 | ERP → WMS | passed | passed | passed |
| LOG-07 | Inventory feed → logistics partner | passed | passed | passed |
| LOG-08 | Barcode data → inventory database | passed | passed | passed |
| LOG-09 | ASN → customer format | passed | passed | passed |
| LOG-10 | Bill of lading → ERP | passed | passed | passed |
| LOG-11 | Customs documents → government format | passed | passed | passed |
| LOG-12 | Shipping manifest → carrier format | passed | passed | passed |
| LOG-13 | GPS data → logistics dashboard | passed | passed | passed |
| LOG-14 | Multiple carrier tracking → unified format | passed | passed | passed |
| LOG-15 | Delivery events → customer notifications | passed | passed | passed |
| LOG-16 | Supplier shipment feed → ERP | passed | passed | passed |
| LOG-17 | Procurement data → logistics provider | passed | passed | passed |
| LOG-18 | Inventory forecast → warehouse system | passed | passed | passed |
| LOG-19 | Purchase orders → supplier portal | passed | passed | passed |
| LOG-20 | Multi-carrier data aggregation | passed | passed | passed |
| MFG-01 | MES → ERP | passed | passed | passed |
| MFG-02 | ERP → MES | passed | passed | passed |
| MFG-03 | Production schedule → plant system | passed | passed | passed |
| MFG-04 | Machine data → production dashboard | passed | passed | passed |
| MFG-05 | Supplier EDI → ERP | passed | passed | passed |
| MFG-06 | Supplier XML → ERP | passed | passed | passed |
| MFG-07 | Supplier CSV → ERP | passed | passed | passed |
| MFG-08 | Inspection report → quality system | passed | passed | passed |
| MFG-09 | Machine logs → quality dashboard | passed | passed | passed |
| MFG-10 | Compliance reports → regulatory format | passed | passed | passed |
| MFG-11 | PLM → ERP | passed | passed | passed |
| MFG-12 | PLM → manufacturing systems | passed | passed | passed |
| MFG-13 | CAD metadata → ERP | passed | passed | passed |
| MFG-14 | Raw material inventory → ERP | passed | passed | passed |
| MFG-15 | Production output → warehouse | passed | passed | passed |
| MFG-16 | IoT sensors → production dashboard | passed | passed | passed |
| MFG-17 | IoT sensors → predictive maintenance platform | passed | passed | passed |
| MFG-18 | SCADA → ERP | passed | passed | passed |
| MFG-19 | PLC data → analytics platform | passed | passed | passed |
| MFG-20 | Machine telemetry → cloud platform | passed | passed | passed |
| GOV-01 | Citizen forms → government database | passed | passed | passed |
| GOV-02 | PDF applications → structured records | passed | passed | passed |
| GOV-03 | Tax reports → government XML | passed | passed | passed |
| GOV-04 | Healthcare data → national registry | passed | passed | passed |
| GOV-05 | Education data → ministry reporting | passed | passed | passed |
| GOV-06 | Land registry → public databases | passed | passed | passed |
| GOV-07 | Procurement data → audit platform | passed | passed | passed |
| GOV-08 | Government ERP → regulatory system | passed | passed | passed |
| GOV-09 | Legacy mainframe → API gateway | passed | passed | passed |
| GOV-10 | Public service portal → back office | passed | passed | passed |
| SAS-01 | Salesforce → Dynamics 365 | passed | passed | passed |
| SAS-02 | HubSpot → Salesforce | passed | passed | passed |
| SAS-03 | Zendesk → ServiceNow | passed | passed | passed |
| SAS-04 | Jira → Azure DevOps | passed | passed | passed |
| SAS-05 | CRM → ERP | passed | passed | passed |
| SAS-06 | CRM → marketing automation | passed | passed | passed |
| SAS-07 | Database → REST API | passed | passed | passed |
| SAS-08 | REST API → GraphQL API | passed | passed | passed |
| SAS-09 | CSV upload → SaaS application | passed | passed | passed |
| SAS-10 | Multi-tenant SaaS data migration | passed | passed | passed |
| AI-01 | Invoice PDF → ERP JSON | passed | passed | passed |
| AI-02 | Purchase order PDF → XML | passed | passed | passed |
| AI-03 | Contract PDF → structured metadata | passed | passed | passed |
| AI-04 | Resume PDF → HR system | passed | passed | passed |
| AI-05 | Insurance claim PDF → claims platform | passed | passed | passed |
| AI-06 | Auto-map source fields to target fields | passed | passed | passed |
| AI-07 | Auto-detect schema changes | passed | passed | passed |
| AI-08 | Auto-generate transformation rules | not automated | not automated | on the roadmap |
| AI-09 | Auto-fix broken integrations | not automated | not automated | on the roadmap |
| AI-10 | Auto-suggest data quality corrections | not automated | not automated | nothing to run |
| AI-11 | Purchase contract (Word) → ERP JSON | passed | passed | passed |
| AI-12 | Delivery note photo → proof of delivery | passed | passed | passed |

## Tests no feature claims yet (69)

Add them to a feature in `test-automation/features/catalogue.yaml`.

- `tests/test_items_git.py::test_a_reviewer_cannot_approve_their_own_change`
- `tests/test_items_git.py::test_a_second_change_to_a_waiting_integration_fails_until_rebased`
- `tests/test_items_git.py::test_an_edit_in_parley_opens_a_pull_request_and_goes_live_when_merged`
- `tests/test_items_git.py::test_an_edit_made_in_git_becomes_a_change_and_problems_fail_the_check`
- `tests/test_items_git.py::test_blob_sha_is_gits_object_id`
- `tests/test_items_git.py::test_breaking_differences_fail_the_check_and_a_merge_does_not_go_live`
- `tests/test_items_git.py::test_export_writes_the_repository_and_status_shows_it_in_step`
- `tests/test_items_git.py::test_merge_without_a_matching_reviewer_waits_for_a_parley_checker`
- `tests/test_items_git.py::test_refresh_reads_a_pull_request_again_when_a_webhook_was_missed`
- `tests/test_items_git.py::test_rejecting_in_parley_says_so_on_the_pull_request`
- `tests/test_items_git.py::test_round_trip_on_every_provider`
- `tests/test_items_git.py::test_settings_keep_names_only_and_need_the_essentials`
- `tests/test_items_git.py::test_webhook_events_are_read_for_each_provider`
- `tests/test_items_git.py::test_webhooks_without_the_shared_secret_are_refused`
- `tests/test_items_git.py::test_when_git_cannot_be_reached_nothing_waits`
- `tests/test_items_incidents.py::test_a_failed_message_becomes_an_incident_with_where_why_and_fix`
- `tests/test_items_incidents.py::test_a_resend_that_fails_again_stays_one_incident_and_a_down_target_is_not_resent`
- `tests/test_items_incidents.py::test_categories_people_can_change_and_old_names_still_read`
- `tests/test_items_incidents.py::test_drift_jobs_pollers_and_secrets_open_and_close_their_own_incidents`
- `tests/test_items_incidents.py::test_envoy_proposes_the_fix_the_person_confirms_and_the_incident_resolves`
- `tests/test_items_incidents.py::test_manual_raising_and_a_tool_that_is_down_is_retried`
- `tests/test_items_incidents.py::test_people_work_on_an_incident`
- `tests/test_items_incidents.py::test_raised_in_jira_servicenow_and_a_webhook_with_updates_one_way`
- `tests/test_items_incidents.py::test_resolved_incidents_follow_message_retention_and_open_ones_stay`
- `tests/test_items_incidents.py::test_settings_keep_secrets_as_names_and_need_a_tool_for_external_mode`
- `tests/test_items_incidents.py::test_teams_gets_a_card_for_matching_new_incidents_only_with_the_ticket`
- `tests/test_items_incidents.py::test_teams_rules_are_checked_and_keep_the_webhook_as_a_secret_name`
- `tests/test_items_incidents.py::test_teams_works_with_incidents_kept_in_parley_only`
- `tests/test_items_languages.py::test_a_person_chooses_their_language`
- `tests/test_items_languages.py::test_a_rule_for_all_integrations_and_one_per_script`
- `tests/test_items_languages.py::test_a_value_the_target_cant_carry_stops_and_the_fix_becomes_a_rule`
- `tests/test_items_languages.py::test_across_scripts_when_asked`
- `tests/test_items_languages.py::test_an_ocr_language_that_isnt_installed_is_named_with_its_package`
- `tests/test_items_languages.py::test_cutting_never_parts_a_letter_from_its_marks`
- `tests/test_items_languages.py::test_dates_with_thai_buddhist_years_and_month_names_in_five_languages`
- `tests/test_items_languages.py::test_different_people_stay_apart`
- `tests/test_items_languages.py::test_encoding_auto_finds_utf8_and_the_listed_legacy_encodings`
- `tests/test_items_languages.py::test_field_names_in_five_languages_are_understood`
- `tests/test_items_languages.py::test_fixed_width_in_display_columns`
- `tests/test_items_languages.py::test_fixed_width_lengths_in_bytes_for_chinese_legacy_files`
- `tests/test_items_languages.py::test_fuzzy_duplicates_in_every_script_and_across_when_asked`
- `tests/test_items_languages.py::test_languages_offered_and_each_catalogue_keeps_its_placeholders`
- `tests/test_items_languages.py::test_lookups_find_a_key_typed_either_way`
- `tests/test_items_languages.py::test_mapping_suggestions_for_field_names_in_each_language`
- `tests/test_items_languages.py::test_matching_two_lists_across_scripts_finds_the_pairs`
- `tests/test_items_languages.py::test_numbers_in_any_script_and_with_french_and_arabic_separators`
- `tests/test_items_languages.py::test_one_unicode_form_whatever_the_sender_typed`
- `tests/test_items_languages.py::test_protected_values_are_not_shown_for_fixing`
- `tests/test_items_languages.py::test_round_trip_in_every_format_and_legacy_encoding`
- `tests/test_items_languages.py::test_scanned_documents_are_read_in_each_language`
- `tests/test_items_languages.py::test_spec_pdfs_embed_fonts_for_every_script_and_keep_the_text`
- `tests/test_items_languages.py::test_suggestions_for_each_script`
- `tests/test_items_languages.py::test_swift_mt_output_is_checked_without_being_asked_and_other_sets`
- `tests/test_items_languages.py::test_thai_sara_am_written_two_ways_is_one_text`
- `tests/test_items_languages.py::test_the_same_name_matches_in_its_own_script`
- `tests/test_items_languages.py::test_the_senders_charset_is_honoured_and_the_text_stored_intact`
- `tests/test_items_languages.py::test_word_exports_lay_arabic_out_right_to_left`
- `tests/test_items_licence.py::test_a_development_licence_is_refused_in_production`
- `tests/test_items_licence.py::test_a_signed_licence_is_read_and_a_changed_one_refused`
- `tests/test_items_licence.py::test_administrators_see_the_whole_licence_and_the_servers_in_use`
- `tests/test_items_licence.py::test_jobs_pause_without_a_licence`
- `tests/test_items_licence.py::test_parley_will_not_start_without_a_valid_licence`
- `tests/test_items_licence.py::test_the_best_licence_wins_and_problems_are_listed`
- `tests/test_items_licence.py::test_the_issuing_tool_signs_with_an_encrypted_key`
- `tests/test_items_licence.py::test_the_licence_file_is_found_on_disk`
- `tests/test_items_licence.py::test_the_private_development_key_is_not_shipped`
- `tests/test_items_licence.py::test_the_signing_key_is_never_written_inside_the_repository`
- `tests/test_items_licence.py::test_when_the_licence_runs_out_parley_stops_until_a_renewal_is_uploaded`
- `tests/test_items_licence.py::test_where_a_licence_stands_by_date`
