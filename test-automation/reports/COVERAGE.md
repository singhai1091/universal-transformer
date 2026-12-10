# Parley use-case coverage

Generated 2026-12-10 by `python test-automation/run.py report`. Do not edit by hand.

**130 use cases** across 8 industries: ✅ 88 ready · 🟡 23 ready with gaps · ⬜ 19 on the roadmap. Automated checks: **110 passed**, 0 failed.

| Industry | Ready | Ready with gaps | Roadmap | Total |
|---|---:|---:|---:|---:|
| Retail | 15 | 1 | 4 | 20 |
| Banking & financial services | 16 | 3 | 1 | 20 |
| Healthcare | 13 | 4 | 3 | 20 |
| Logistics & supply chain | 16 | 3 | 1 | 20 |
| Manufacturing | 14 | 5 | 1 | 20 |
| Government & public sector | 6 | 3 | 1 | 10 |
| SaaS & technology | 8 | 2 | 0 | 10 |
| AI-assisted (cross-industry) | 0 | 2 | 8 | 10 |

Status: ✅ ready (runs today, checked automatically) · 🟡 ready with gaps (the transformation runs today; something around it is on the roadmap) · ⬜ roadmap (sample data and target prepared; needs a capability that isn't built yet).

## Retail

| ID | Use case | Status | From → to | Check | Gaps |
|---|---|---|---|---|---|
| [RET-01](../use-cases/retail/RET-01-excel-product-catalogue-to-shopify/usecase.yaml) | Excel product catalogue → Shopify | 🟡 Ready with gaps | Excel catalogue (exported as CSV) → Shopify product API (illustrative shape) | ✔ passed | Native .xlsx files as message input (today: save as CSV) — roadmap item 19 |
| [RET-02](../use-cases/retail/RET-02-erp-product-data-to-amazon-marketplace/usecase.yaml) | ERP product data → Amazon marketplace | ✅ Ready | ERP product master → Amazon listings payload (illustrative) | ✔ passed | Calling the marketplace API directly needs the REST connector template — roadmap item 15 (HTTP delivery works today) |
| [RET-03](../use-cases/retail/RET-03-erp-product-data-to-lazada/usecase.yaml) | ERP product data → Lazada | ✅ Ready | ERP product master → Lazada product create (illustrative) | ✔ passed | — |
| [RET-04](../use-cases/retail/RET-04-erp-product-data-to-shopee/usecase.yaml) | ERP product data → Shopee | ✅ Ready | ERP product master → Shopee add item (illustrative) | ✔ passed | — |
| [RET-05](../use-cases/retail/RET-05-pim-to-e-commerce-platform/usecase.yaml) | PIM → e-commerce platform | ✅ Ready | PIM export (XML) → E-commerce product import (JSON) | ✔ passed | — |
| [RET-06](../use-cases/retail/RET-06-csv-product-feed-to-json-product-feed/usecase.yaml) | CSV product feed → JSON product feed | ✅ Ready | Supplier CSV feed → JSON product feed | ✔ passed | — |
| [RET-07](../use-cases/retail/RET-07-warehouse-inventory-to-marketplace-stock-update/usecase.yaml) | Warehouse inventory → marketplace stock update | ✅ Ready | WMS inventory report → Marketplace stock update (illustrative) | ✔ passed | Calculating available = on hand − reserved inside Parley needs calculation transforms — roadmap item 19 |
| [RET-08](../use-cases/retail/RET-08-pos-inventory-to-erp-inventory/usecase.yaml) | POS inventory → ERP inventory | ✅ Ready | POS end-of-day export → ERP inventory posting (XML) | ✔ passed | — |
| [RET-09](../use-cases/retail/RET-09-erp-inventory-to-shopify/usecase.yaml) | ERP inventory → Shopify | ✅ Ready | ERP product master → Shopify inventory levels (illustrative) | ✔ passed | — |
| [RET-10](../use-cases/retail/RET-10-supplier-stock-feed-to-internal-inventory/usecase.yaml) | Supplier stock feed → internal inventory | ✅ Ready | Supplier fixed-width stock file → Internal inventory (JSON) | ✔ passed | — |
| [RET-11](../use-cases/retail/RET-11-erp-pricing-to-marketplace-pricing/usecase.yaml) | ERP pricing → marketplace pricing | ✅ Ready | ERP product master → Marketplace price update (illustrative) | ✔ passed | — |
| [RET-12](../use-cases/retail/RET-12-multi-currency-price-conversion/usecase.yaml) | Multi-currency price conversion | ⬜ Roadmap | ERP price list → Regional price lists | — | Live FX-rate lookup (enrichment) — roadmap item 16; Multiplying and rounding amounts — roadmap item 19 |
| [RET-13](../use-cases/retail/RET-13-tax-inclusive-to-tax-exclusive-price-format/usecase.yaml) | Tax-inclusive → tax-exclusive price format | ⬜ Roadmap | Shelf price list (GST inclusive) → B2B price list (net of GST) | — | Dividing by (1 + tax rate) and rounding — calculation transforms, roadmap item 19 |
| [RET-14](../use-cases/retail/RET-14-promotional-pricing-synchronisation/usecase.yaml) | Promotional pricing synchronisation | ✅ Ready | Promotion plan → Shop sale-price schedule (JSON) | ✔ passed | — |
| [RET-15](../use-cases/retail/RET-15-marketplace-order-to-erp-sales-order/usecase.yaml) | Marketplace order → ERP sales order | ✅ Ready | Marketplace order (JSON) → ERP sales order (XML) | ✔ passed | — |
| [RET-16](../use-cases/retail/RET-16-website-order-to-warehouse-system/usecase.yaml) | Website order → warehouse system | ✅ Ready | Web shop order (XML) → WMS pick import (CSV) | ✔ passed | — |
| [RET-17](../use-cases/retail/RET-17-edi-purchase-order-to-internal-erp/usecase.yaml) | EDI purchase order → internal ERP | ⬜ Roadmap | EDI X12 850 purchase order → ERP sales order (XML) | — | EDI X12 / EDIFACT syntax codec — roadmap item 19 (the mapping itself works like RET-15 once parsed) |
| [RET-18](../use-cases/retail/RET-18-pdf-purchase-order-to-structured-json/usecase.yaml) | PDF purchase order → structured JSON | ⬜ Roadmap | PDF purchase order → Purchase order (JSON) | — | Reading PDFs and scanned documents (document understanding) — roadmap items 17 and 19 |
| [RET-19](../use-cases/retail/RET-19-crm-customer-data-to-loyalty-platform/usecase.yaml) | CRM customer data → loyalty platform | ✅ Ready | CRM customers (JSON) → Loyalty platform members (JSON) | ✔ passed | — |
| [RET-20](../use-cases/retail/RET-20-retail-customer-data-to-marketing-platform/usecase.yaml) | Retail customer data → marketing platform | ✅ Ready | CRM customers (JSON) → Marketing platform contact import (CSV) | ✔ passed | Sending only opted-in customers (filtering rows) — orchestration, roadmap item 18; today the consent flag is passed on |

## Banking & financial services

| ID | Use case | Status | From → to | Check | Gaps |
|---|---|---|---|---|---|
| [BNK-01](../use-cases/banking/BNK-01-swift-mt103-to-iso-20022-pacs-008/usecase.yaml) | SWIFT MT103 → ISO 20022 pacs.008 | ✅ Ready | SWIFT MT103 (tag:value text) → ISO 20022 pacs.008.001.08 | ✔ passed | Confirm field use against your own MT/MX usage guidelines (format directory) |
| [BNK-02](../use-cases/banking/BNK-02-iso-20022-pacs-008-to-legacy-banking-format/usecase.yaml) | ISO 20022 pacs.008 → legacy banking format | ✅ Ready | ISO 20022 pacs.008 → Legacy fixed-width payment record | ✔ passed | — |
| [BNK-03](../use-cases/banking/BNK-03-bank-payment-file-to-core-banking-system/usecase.yaml) | Bank payment file → core banking system | ✅ Ready | Payment CSV file → Core banking payment instruction (XML) | ✔ passed | — |
| [BNK-04](../use-cases/banking/BNK-04-internal-transaction-data-to-regulatory-xml/usecase.yaml) | Internal transaction data → regulatory XML | ✅ Ready | Transaction data mart (JSON) → Regulatory return (XML, illustrative) | ✔ passed | Validate against the regulator's XSD by uploading it to the format directory (works today) |
| [BNK-05](../use-cases/banking/BNK-05-csv-reports-to-xbrl-reporting/usecase.yaml) | CSV reports → XBRL reporting | 🟡 Ready with gaps | Finance report (CSV) → XBRL instance (simplified) | ✔ passed | Real XBRL uses one element per concept with taxonomy namespaces; dynamic element names — roadmap item 19; Taxonomy validation: upload the regulator's XSDs to the format directory |
| [BNK-06](../use-cases/banking/BNK-06-excel-financial-reports-to-regulator-format/usecase.yaml) | Excel financial reports → regulator format | 🟡 Ready with gaps | Excel return (exported as CSV) → Regulator return template (XML) | ✔ passed | Native .xlsx files as message input (today: save as CSV) — roadmap item 19 |
| [BNK-07](../use-cases/banking/BNK-07-crm-customer-data-to-core-banking/usecase.yaml) | CRM customer data → core banking | ✅ Ready | CRM customer (JSON) → Core banking CIF create (XML) | ✔ passed | — |
| [BNK-08](../use-cases/banking/BNK-08-kyc-forms-to-structured-compliance-data/usecase.yaml) | KYC forms → structured compliance data | ✅ Ready | Online KYC form submission (JSON) → Compliance profile (JSON) | ✔ passed | — |
| [BNK-09](../use-cases/banking/BNK-09-pdf-onboarding-forms-to-compliance-platform/usecase.yaml) | PDF onboarding forms → compliance platform | ⬜ Roadmap | PDF onboarding form → Compliance profile (JSON) | — | Reading PDFs and scanned documents (document understanding) — roadmap items 17 and 19 |
| [BNK-10](../use-cases/banking/BNK-10-transaction-logs-to-risk-engine/usecase.yaml) | Transaction logs → risk engine | ✅ Ready | Channel transaction log (key=value) → Risk engine score request (JSON) | ✔ passed | Streaming log sources (Kafka works today; syslog/file tailing connector — roadmap item 15) |
| [BNK-11](../use-cases/banking/BNK-11-card-system-data-to-fraud-system/usecase.yaml) | Card system data → fraud system | ✅ Ready | Card switch authorisation file (fixed width) → Fraud system event (JSON) | ✔ passed | Amounts in minor units (cents) need division — calculation transforms, roadmap item 19; shown here in whole units |
| [BNK-12](../use-cases/banking/BNK-12-aml-alerts-to-investigation-platform/usecase.yaml) | AML alerts → investigation platform | ✅ Ready | AML monitoring alerts (CSV) → Case management API (JSON) | ✔ passed | — |
| [BNK-13](../use-cases/banking/BNK-13-treasury-data-to-erp/usecase.yaml) | Treasury data → ERP | ✅ Ready | Treasury management system deals (JSON) → ERP journal import (CSV) | ✔ passed | — |
| [BNK-14](../use-cases/banking/BNK-14-fx-data-to-risk-system/usecase.yaml) | FX data → risk system | ✅ Ready | Market data FX rates (CSV) → Risk system market data (JSON) | ✔ passed | — |
| [BNK-15](../use-cases/banking/BNK-15-trade-settlement-messages-to-back-office/usecase.yaml) | Trade settlement messages → back office | ✅ Ready | SWIFT MT541 (tag:value text) → Back-office settlement record (JSON) | ✔ passed | Confirm field use against your own MT usage guidelines (format directory) |
| [BNK-16](../use-cases/banking/BNK-16-legacy-mainframe-to-rest-api/usecase.yaml) | Legacy mainframe → REST API | 🟡 Ready with gaps | Mainframe extract (fixed width, ASCII) → REST API customer resource (JSON) | ✔ passed | EBCDIC encoding and COBOL copybooks (packed decimals) — roadmap item 19 |
| [BNK-17](../use-cases/banking/BNK-17-xml-and-json-banking-systems/usecase.yaml) | XML ↔ JSON banking systems | ✅ Ready | Core banking accounts extract (XML) → Digital channel accounts (JSON) | ✔ passed | — |
| [BNK-18](../use-cases/banking/BNK-18-csv-and-core-banking-platform/usecase.yaml) | CSV ↔ core banking platform | ✅ Ready | Core banking accounts extract (XML) → Reporting tool import (CSV) | ✔ passed | — |
| [BNK-19](../use-cases/banking/BNK-19-loan-system-and-crm/usecase.yaml) | Loan system ↔ CRM | ✅ Ready | Loan management system (JSON) → CRM loan records (JSON) | ✔ passed | — |
| [BNK-20](../use-cases/banking/BNK-20-credit-scoring-system-and-erp/usecase.yaml) | Credit scoring system ↔ ERP | ✅ Ready | Credit scoring response (XML) → ERP credit limit update (JSON) | ✔ passed | — |

## Healthcare

| ID | Use case | Status | From → to | Check | Gaps |
|---|---|---|---|---|---|
| [HLT-01](../use-cases/healthcare/HLT-01-hl7-v2-to-fhir/usecase.yaml) | HL7 v2 → FHIR | ⬜ Roadmap | HL7 v2.5 ADT^A01 → FHIR R4 Patient + Encounter (JSON) | — | HL7 v2 (pipe-delimited segments) codec — roadmap item 19 |
| [HLT-02](../use-cases/healthcare/HLT-02-fhir-to-hl7-v2/usecase.yaml) | FHIR → HL7 v2 | ⬜ Roadmap | FHIR R4 Patient (JSON) → HL7 v2.5 ADT^A08 | — | HL7 v2 (pipe-delimited segments) codec — roadmap item 19 |
| [HLT-03](../use-cases/healthcare/HLT-03-emr-to-hospital-information-system/usecase.yaml) | EMR → hospital information system | ✅ Ready | EMR patient (FHIR R4 JSON) → HIS patient registration (XML) | ✔ passed | — |
| [HLT-04](../use-cases/healthcare/HLT-04-laboratory-results-to-emr/usecase.yaml) | Laboratory results → EMR | ✅ Ready | Laboratory system results (CSV) → FHIR Bundle of Observations (JSON) | ✔ passed | Analysers that send HL7 v2 ORU^R01 instead of CSV need the HL7 v2 codec — roadmap item 19 |
| [HLT-05](../use-cases/healthcare/HLT-05-radiology-reports-to-emr/usecase.yaml) | Radiology reports → EMR | ✅ Ready | RIS report (XML) → FHIR DiagnosticReport (JSON) | ✔ passed | — |
| [HLT-06](../use-cases/healthcare/HLT-06-registration-forms-to-patient-record/usecase.yaml) | Registration forms → patient record | ✅ Ready | Registration kiosk form (JSON) → FHIR Patient (JSON) | ✔ passed | — |
| [HLT-07](../use-cases/healthcare/HLT-07-pdf-medical-record-to-structured-data/usecase.yaml) | PDF medical record → structured data | ⬜ Roadmap | Scanned PDF discharge summary → FHIR Composition (JSON) | — | Reading PDFs and scanned documents (document understanding) — roadmap items 17 and 19 |
| [HLT-08](../use-cases/healthcare/HLT-08-insurance-claim-form-to-hospital-billing/usecase.yaml) | Insurance claim form → hospital billing | ✅ Ready | Insurance claim form (JSON) → Hospital billing import (CSV) | ✔ passed | — |
| [HLT-09](../use-cases/healthcare/HLT-09-hospital-a-to-hospital-b-data-exchange/usecase.yaml) | Hospital A → Hospital B data exchange | ✅ Ready | Hospital A FHIR Patient (JSON) → Hospital B FHIR Patient (JSON) | ✔ passed | Patient matching across hospitals (master patient index lookup) — enrichment, roadmap item 16 |
| [HLT-10](../use-cases/healthcare/HLT-10-specialist-clinic-to-hospital/usecase.yaml) | Specialist clinic → hospital | ✅ Ready | Clinic referral (JSON) → FHIR ServiceRequest (JSON) | ✔ passed | — |
| [HLT-11](../use-cases/healthcare/HLT-11-healthcare-provider-to-insurer/usecase.yaml) | Healthcare provider → insurer | ✅ Ready | Treatment record (XML) → FHIR Claim (JSON) | ✔ passed | Charge amounts per procedure come from the tariff table — enrichment, roadmap item 16 |
| [HLT-12](../use-cases/healthcare/HLT-12-treatment-records-to-insurance-claims/usecase.yaml) | Treatment records → insurance claims | ✅ Ready | Treatment record (XML) → Insurer claim submission (XML) | ✔ passed | — |
| [HLT-13](../use-cases/healthcare/HLT-13-billing-system-to-government-submission/usecase.yaml) | Billing system → government submission | ✅ Ready | Billing system export (CSV) → Government subsidy submission (XML, illustrative) | ✔ passed | Sending only subsidised visits (filtering rows) — orchestration, roadmap item 18 |
| [HLT-14](../use-cases/healthcare/HLT-14-insurance-claims-to-erp/usecase.yaml) | Insurance claims → ERP | ✅ Ready | Insurer claim decisions (JSON) → ERP receivables update (CSV) | ✔ passed | — |
| [HLT-15](../use-cases/healthcare/HLT-15-hl7-validation/usecase.yaml) | HL7 validation | 🟡 Ready with gaps | FHIR Patient (JSON) → Validated FHIR Patient (JSON) | ✔ passed | HL7 v2 message validation needs the HL7 v2 codec — roadmap item 19; FHIR validation with the hospital's JSON Schema works today |
| [HLT-16](../use-cases/healthcare/HLT-16-icd-coding-conversion/usecase.yaml) | ICD coding conversion | 🟡 Ready with gaps | Historic diagnoses (ICD-9) → Diagnoses (ICD-10) | ✔ passed | Full code maps (tens of thousands of codes) belong in reference tables — enrichment, roadmap item 16 |
| [HLT-17](../use-cases/healthcare/HLT-17-snomed-mapping/usecase.yaml) | SNOMED mapping | 🟡 Ready with gaps | Local problem list codes (CSV) → Coded problem list (JSON) | ✔ passed | SNOMED CT is licensed content the hospital holds; large maps belong in reference tables — roadmap item 16 |
| [HLT-18](../use-cases/healthcare/HLT-18-clinical-audit-reports/usecase.yaml) | Clinical audit reports | ✅ Ready | Clinical audit results (JSON) → Quality report (CSV) | ✔ passed | Compliance percentage (compliant ÷ observed) — calculation transforms, roadmap item 19 |
| [HLT-19](../use-cases/healthcare/HLT-19-medical-device-data-to-emr/usecase.yaml) | Medical device data → EMR | ✅ Ready | Patient monitor gateway (JSON) → FHIR Observations (JSON) | ✔ passed | — |
| [HLT-20](../use-cases/healthcare/HLT-20-iot-monitoring-device-to-hospital-dashboard/usecase.yaml) | IoT monitoring device → hospital dashboard | 🟡 Ready with gaps | IoT monitor gateway (JSON) → Ward dashboard feed (JSON) | ✔ passed | High-frequency device streams (MQTT) connector — roadmap item 15; alert thresholds — business rules work today |

## Logistics & supply chain

| ID | Use case | Status | From → to | Check | Gaps |
|---|---|---|---|---|---|
| [LOG-01](../use-cases/logistics/LOG-01-transport-order-to-carrier-format/usecase.yaml) | Transport order → carrier format | ✅ Ready | TMS transport order (XML) → Carrier booking request (JSON) | ✔ passed | — |
| [LOG-02](../use-cases/logistics/LOG-02-shipment-data-to-dhl/usecase.yaml) | Shipment data → DHL | ✅ Ready | Shipping system shipment (JSON) → DHL Express shipment request (illustrative) | ✔ passed | Calling the carrier API and storing the label it returns — REST connector, roadmap item 15 (HTTP delivery works today) |
| [LOG-03](../use-cases/logistics/LOG-03-shipment-data-to-fedex/usecase.yaml) | Shipment data → FedEx | ✅ Ready | Shipping system shipment (JSON) → FedEx ship request (illustrative) | ✔ passed | — |
| [LOG-04](../use-cases/logistics/LOG-04-shipment-data-to-ups/usecase.yaml) | Shipment data → UPS | ✅ Ready | Shipping system shipment (JSON) → UPS shipment request (illustrative) | ✔ passed | — |
| [LOG-05](../use-cases/logistics/LOG-05-wms-to-erp/usecase.yaml) | WMS → ERP | ✅ Ready | WMS shipment confirmation (XML) → ERP goods issue (JSON) | ✔ passed | — |
| [LOG-06](../use-cases/logistics/LOG-06-erp-to-wms/usecase.yaml) | ERP → WMS | ✅ Ready | ERP outbound delivery (JSON) → WMS pick order (XML) | ✔ passed | — |
| [LOG-07](../use-cases/logistics/LOG-07-inventory-feed-to-logistics-partner/usecase.yaml) | Inventory feed → logistics partner | ✅ Ready | Inventory feed (CSV) → 3PL stock position (JSON) | ✔ passed | — |
| [LOG-08](../use-cases/logistics/LOG-08-barcode-data-to-inventory-database/usecase.yaml) | Barcode data → inventory database | 🟡 Ready with gaps | Handheld scanner export (CSV) → Inventory count rows (JSON) | ✔ passed | Writing rows straight into the database — database connector, roadmap item 15; Barcode → SKU lookup — enrichment, roadmap item 16 |
| [LOG-09](../use-cases/logistics/LOG-09-asn-to-customer-format/usecase.yaml) | ASN → customer format | ✅ Ready | Supplier ASN (XML) → Customer receiving notice (JSON) | ✔ passed | EDI 856 / DESADV ASNs need the EDI codec — roadmap item 19 |
| [LOG-10](../use-cases/logistics/LOG-10-bill-of-lading-to-erp/usecase.yaml) | Bill of lading → ERP | ✅ Ready | Electronic bill of lading (XML) → ERP inbound shipment (JSON) | ✔ passed | — |
| [LOG-11](../use-cases/logistics/LOG-11-customs-documents-to-government-format/usecase.yaml) | Customs documents → government format | ✅ Ready | Export declaration (JSON) → Customs declaration (XML, illustrative) | ✔ passed | — |
| [LOG-12](../use-cases/logistics/LOG-12-shipping-manifest-to-carrier-format/usecase.yaml) | Shipping manifest → carrier format | ✅ Ready | Manifest (CSV) → Airline cargo manifest (XML, illustrative) | ✔ passed | — |
| [LOG-13](../use-cases/logistics/LOG-13-gps-data-to-logistics-dashboard/usecase.yaml) | GPS data → logistics dashboard | 🟡 Ready with gaps | Telematics GPS export (CSV) → Fleet dashboard feed (GeoJSON) | ✔ passed | Continuous telematics streams (MQTT) connector — roadmap item 15 |
| [LOG-14](../use-cases/logistics/LOG-14-multiple-carrier-tracking-to-unified-format/usecase.yaml) | Multiple carrier tracking → unified format | 🟡 Ready with gaps | Carrier tracking events (JSON) → Unified tracking events (JSON) | ✔ passed | One integration per carrier today; routing every carrier through one flow — orchestration, roadmap item 18 |
| [LOG-15](../use-cases/logistics/LOG-15-delivery-events-to-customer-notifications/usecase.yaml) | Delivery events → customer notifications | ✅ Ready | Delivery event (JSON) → Notification service request (JSON) | ✔ passed | — |
| [LOG-16](../use-cases/logistics/LOG-16-supplier-shipment-feed-to-erp/usecase.yaml) | Supplier shipment feed → ERP | ✅ Ready | Supplier shipment feed (JSON) → ERP inbound delivery (XML) | ✔ passed | — |
| [LOG-17](../use-cases/logistics/LOG-17-procurement-data-to-logistics-provider/usecase.yaml) | Procurement data → logistics provider | ✅ Ready | Purchase order (XML) → Forwarder booking request (JSON) | ✔ passed | — |
| [LOG-18](../use-cases/logistics/LOG-18-inventory-forecast-to-warehouse-system/usecase.yaml) | Inventory forecast → warehouse system | ✅ Ready | Demand planning forecast (CSV) → WMS forecast import (XML) | ✔ passed | — |
| [LOG-19](../use-cases/logistics/LOG-19-purchase-orders-to-supplier-portal/usecase.yaml) | Purchase orders → supplier portal | ✅ Ready | Purchase order (XML) → Supplier portal order (JSON) | ✔ passed | EDI 850 / ORDERS purchase orders need the EDI codec — roadmap item 19 |
| [LOG-20](../use-cases/logistics/LOG-20-multi-carrier-data-aggregation/usecase.yaml) | Multi-carrier data aggregation | ⬜ Roadmap | Several carrier feeds → Daily carrier performance report (CSV) | — | Merging several inputs into one output — orchestration, roadmap item 18 |

## Manufacturing

| ID | Use case | Status | From → to | Check | Gaps |
|---|---|---|---|---|---|
| [MFG-01](../use-cases/manufacturing/MFG-01-mes-to-erp/usecase.yaml) | MES → ERP | ✅ Ready | MES confirmations (JSON) → ERP production confirmation (XML) | ✔ passed | — |
| [MFG-02](../use-cases/manufacturing/MFG-02-erp-to-mes/usecase.yaml) | ERP → MES | ✅ Ready | ERP production orders (XML) → MES work order (JSON) | ✔ passed | — |
| [MFG-03](../use-cases/manufacturing/MFG-03-production-schedule-to-plant-system/usecase.yaml) | Production schedule → plant system | ✅ Ready | Planning schedule (CSV) → Line control schedule (XML) | ✔ passed | — |
| [MFG-04](../use-cases/manufacturing/MFG-04-machine-data-to-production-dashboard/usecase.yaml) | Machine data → production dashboard | ✅ Ready | Machine controller snapshot (JSON) → Dashboard tile feed (JSON) | ✔ passed | OEE = availability × performance × quality needs calculation transforms — roadmap item 19 |
| [MFG-05](../use-cases/manufacturing/MFG-05-supplier-edi-to-erp/usecase.yaml) | Supplier EDI → ERP | ⬜ Roadmap | EDIFACT DELFOR → ERP delivery schedule (XML) | — | EDI X12 / EDIFACT syntax codec — roadmap item 19 |
| [MFG-06](../use-cases/manufacturing/MFG-06-supplier-xml-to-erp/usecase.yaml) | Supplier XML → ERP | ✅ Ready | Supplier e-invoice (XML) → ERP incoming invoice (JSON) | ✔ passed | Three-way match with the PO and goods receipt — enrichment, roadmap item 16 |
| [MFG-07](../use-cases/manufacturing/MFG-07-supplier-csv-to-erp/usecase.yaml) | Supplier CSV → ERP | ✅ Ready | Supplier order confirmation (CSV) → ERP PO confirmation (XML) | ✔ passed | — |
| [MFG-08](../use-cases/manufacturing/MFG-08-inspection-report-to-quality-system/usecase.yaml) | Inspection report → quality system | ✅ Ready | Inspection app results (JSON) → QMS inspection lot result (XML) | ✔ passed | — |
| [MFG-09](../use-cases/manufacturing/MFG-09-machine-logs-to-quality-dashboard/usecase.yaml) | Machine logs → quality dashboard | ✅ Ready | Machine alarm log (key=value) → Quality dashboard event (JSON) | ✔ passed | — |
| [MFG-10](../use-cases/manufacturing/MFG-10-compliance-reports-to-regulatory-format/usecase.yaml) | Compliance reports → regulatory format | ✅ Ready | EHS emissions report (JSON) → Environmental return (XML, illustrative) | ✔ passed | — |
| [MFG-11](../use-cases/manufacturing/MFG-11-plm-to-erp/usecase.yaml) | PLM → ERP | ✅ Ready | PLM released BOM (XML) → ERP BOM create (JSON) | ✔ passed | — |
| [MFG-12](../use-cases/manufacturing/MFG-12-plm-to-manufacturing-systems/usecase.yaml) | PLM → manufacturing systems | ✅ Ready | PLM released BOM (XML) → MES product definition (XML) | ✔ passed | — |
| [MFG-13](../use-cases/manufacturing/MFG-13-cad-metadata-to-erp/usecase.yaml) | CAD metadata → ERP | ✅ Ready | CAD metadata (XML) → ERP material master update (JSON) | ✔ passed | — |
| [MFG-14](../use-cases/manufacturing/MFG-14-raw-material-inventory-to-erp/usecase.yaml) | Raw material inventory → ERP | ✅ Ready | Store system stock (CSV) → ERP physical inventory count (XML) | ✔ passed | — |
| [MFG-15](../use-cases/manufacturing/MFG-15-production-output-to-warehouse/usecase.yaml) | Production output → warehouse | ✅ Ready | Line output events (JSON) → WMS put-away request (CSV) | ✔ passed | — |
| [MFG-16](../use-cases/manufacturing/MFG-16-iot-sensors-to-production-dashboard/usecase.yaml) | IoT sensors → production dashboard | 🟡 Ready with gaps | IoT gateway payload (JSON) → Dashboard metrics (JSON) | ✔ passed | Continuous sensor streams (MQTT / OPC UA) connector — roadmap item 15 |
| [MFG-17](../use-cases/manufacturing/MFG-17-iot-sensors-to-predictive-maintenance-platform/usecase.yaml) | IoT sensors → predictive maintenance platform | 🟡 Ready with gaps | IoT gateway payload (JSON) → Predictive maintenance input (CSV) | ✔ passed | Continuous sensor streams (MQTT / OPC UA) connector — roadmap item 15 |
| [MFG-18](../use-cases/manufacturing/MFG-18-scada-to-erp/usecase.yaml) | SCADA → ERP | 🟡 Ready with gaps | SCADA historian export (CSV) → ERP utility consumption posting (JSON) | ✔ passed | Live OPC UA / historian connector — roadmap item 15 (CSV export works today) |
| [MFG-19](../use-cases/manufacturing/MFG-19-plc-data-to-analytics-platform/usecase.yaml) | PLC data → analytics platform | 🟡 Ready with gaps | PLC gateway output (key=value) → Analytics event (JSON) | ✔ passed | Direct PLC protocols (Modbus, S7, OPC UA) — connector, roadmap item 15 |
| [MFG-20](../use-cases/manufacturing/MFG-20-machine-telemetry-to-cloud-platform/usecase.yaml) | Machine telemetry → cloud platform | 🟡 Ready with gaps | Machine controller snapshot (JSON) → Cloud IoT device message (JSON) | ✔ passed | Publishing over MQTT / AMQP to the cloud IoT hub — connector, roadmap item 15 (Kafka and RabbitMQ work today) |

## Government & public sector

| ID | Use case | Status | From → to | Check | Gaps |
|---|---|---|---|---|---|
| [GOV-01](../use-cases/government/GOV-01-citizen-forms-to-government-database/usecase.yaml) | Citizen forms → government database | 🟡 Ready with gaps | Online application form (JSON) → Case database record (JSON) | ✔ passed | Inserting straight into the database — database connector, roadmap item 15 (HTTP delivery works today) |
| [GOV-02](../use-cases/government/GOV-02-pdf-applications-to-structured-records/usecase.yaml) | PDF applications → structured records | ⬜ Roadmap | Scanned PDF application → Case database record (JSON) | — | Reading PDFs and scanned documents (document understanding) — roadmap items 17 and 19 |
| [GOV-03](../use-cases/government/GOV-03-tax-reports-to-government-xml/usecase.yaml) | Tax reports → government XML | ✅ Ready | Tax computation (CSV) → Corporate tax return (XML, illustrative) | ✔ passed | — |
| [GOV-04](../use-cases/government/GOV-04-healthcare-data-to-national-registry/usecase.yaml) | Healthcare data → national registry | ✅ Ready | Hospital notifications (JSON) → National disease registry submission (XML, illustrative) | ✔ passed | — |
| [GOV-05](../use-cases/government/GOV-05-education-data-to-ministry-reporting/usecase.yaml) | Education data → ministry reporting | ✅ Ready | School enrolment export (CSV) → Ministry enrolment return (JSON) | ✔ passed | Totals per level (sums) — calculation transforms, roadmap item 19 |
| [GOV-06](../use-cases/government/GOV-06-land-registry-to-public-databases/usecase.yaml) | Land registry → public databases | 🟡 Ready with gaps | Land registry title update (XML) → Open-data property record (JSON) | ✔ passed | Writing to the public database — database connector, roadmap item 15 |
| [GOV-07](../use-cases/government/GOV-07-procurement-data-to-audit-platform/usecase.yaml) | Procurement data → audit platform | ✅ Ready | e-Procurement awards (JSON) → Audit platform import (CSV) | ✔ passed | — |
| [GOV-08](../use-cases/government/GOV-08-government-erp-to-regulatory-system/usecase.yaml) | Government ERP → regulatory system | ✅ Ready | Agency ERP GL extract (XML) → Central finance submission (JSON) | ✔ passed | — |
| [GOV-09](../use-cases/government/GOV-09-legacy-mainframe-to-api-gateway/usecase.yaml) | Legacy mainframe → API gateway | 🟡 Ready with gaps | Mainframe batch file (fixed width, ASCII) → API gateway resource (JSON) | ✔ passed | EBCDIC encoding and COBOL copybooks (packed decimals) — roadmap item 19 |
| [GOV-10](../use-cases/government/GOV-10-public-service-portal-to-back-office/usecase.yaml) | Public service portal → back office | ✅ Ready | Citizen app service request (JSON) → Works management job (XML) | ✔ passed | — |

## SaaS & technology

| ID | Use case | Status | From → to | Check | Gaps |
|---|---|---|---|---|---|
| [SAS-01](../use-cases/saas/SAS-01-salesforce-to-dynamics-365/usecase.yaml) | Salesforce → Dynamics 365 | ✅ Ready | Salesforce Account query result (JSON) → Dynamics 365 accounts (JSON, illustrative) | ✔ passed | Calling both CRMs' APIs with paging — REST connector, roadmap item 15 |
| [SAS-02](../use-cases/saas/SAS-02-hubspot-to-salesforce/usecase.yaml) | HubSpot → Salesforce | ✅ Ready | HubSpot contacts (JSON) → Salesforce Lead composite request (JSON) | ✔ passed | — |
| [SAS-03](../use-cases/saas/SAS-03-zendesk-to-servicenow/usecase.yaml) | Zendesk → ServiceNow | ✅ Ready | Zendesk ticket (JSON) → ServiceNow incident (JSON) | ✔ passed | — |
| [SAS-04](../use-cases/saas/SAS-04-jira-to-azure-devops/usecase.yaml) | Jira → Azure DevOps | ✅ Ready | Jira issue (JSON) → Azure DevOps work item fields (JSON) | ✔ passed | Azure DevOps expects a JSON-Patch list; a root-level list output — roadmap item 19 |
| [SAS-05](../use-cases/saas/SAS-05-crm-to-erp/usecase.yaml) | CRM → ERP | ✅ Ready | CRM won opportunity (JSON) → ERP sales order (XML) | ✔ passed | — |
| [SAS-06](../use-cases/saas/SAS-06-crm-to-marketing-automation/usecase.yaml) | CRM → marketing automation | ✅ Ready | CRM contacts (JSON) → Marketing platform bulk upsert (JSON) | ✔ passed | — |
| [SAS-07](../use-cases/saas/SAS-07-database-to-rest-api/usecase.yaml) | Database → REST API | 🟡 Ready with gaps | Database query result (CSV export) → REST API resource (JSON) | ✔ passed | Reading the database directly (query, polling) — database connector, roadmap item 15 |
| [SAS-08](../use-cases/saas/SAS-08-rest-api-to-graphql-api/usecase.yaml) | REST API → GraphQL API | ✅ Ready | REST order payload (JSON) → GraphQL mutation request (JSON) | ✔ passed | — |
| [SAS-09](../use-cases/saas/SAS-09-csv-upload-to-saas-application/usecase.yaml) | CSV upload → SaaS application | ✅ Ready | HR upload (CSV) → SaaS bulk user create (JSON) | ✔ passed | — |
| [SAS-10](../use-cases/saas/SAS-10-multi-tenant-saas-data-migration/usecase.yaml) | Multi-tenant SaaS data migration | 🟡 Ready with gaps | Source tenant export (JSON) → Target tenant import (JSON) | ✔ passed | Large-volume batching, ordering and restart — orchestration, roadmap item 18; Owner/user re-keying tables — enrichment, roadmap item 16 |

## AI-assisted (cross-industry)

| ID | Use case | Status | From → to | Check | Gaps |
|---|---|---|---|---|---|
| [AI-01](../use-cases/ai/AI-01-invoice-pdf-to-erp-json/usecase.yaml) | Invoice PDF → ERP JSON | ⬜ Roadmap | Supplier invoice (PDF) → ERP incoming invoice (JSON) | — | Reading PDFs and scanned documents (document understanding) — roadmap items 17 and 19 |
| [AI-02](../use-cases/ai/AI-02-purchase-order-pdf-to-xml/usecase.yaml) | Purchase order PDF → XML | ⬜ Roadmap | Customer purchase order (PDF) → ERP sales order (XML) | — | Reading PDFs and scanned documents (document understanding) — roadmap items 17 and 19 |
| [AI-03](../use-cases/ai/AI-03-contract-pdf-to-structured-metadata/usecase.yaml) | Contract PDF → structured metadata | ⬜ Roadmap | Contract (PDF) → Contract metadata (JSON) | — | Reading PDFs and extracting clauses (document understanding with an AI model) — roadmap items 17 and 19 |
| [AI-04](../use-cases/ai/AI-04-resume-pdf-to-hr-system/usecase.yaml) | Resume PDF → HR system | ⬜ Roadmap | Candidate CV (PDF) → HR candidate profile (JSON) | — | Reading PDFs (document understanding with an AI model) — roadmap items 17 and 19 |
| [AI-05](../use-cases/ai/AI-05-insurance-claim-pdf-to-claims-platform/usecase.yaml) | Insurance claim PDF → claims platform | ⬜ Roadmap | Insurance claim form (PDF) → Claims platform FNOL (JSON) | — | Reading PDFs and scanned documents (document understanding) — roadmap items 17 and 19 |
| [AI-06](../use-cases/ai/AI-06-auto-map-source-fields-to-target-fields/usecase.yaml) | Auto-map source fields to target fields | 🟡 Ready with gaps | Legacy payment file (JSON) → Payment message (XML) | ✔ passed | Today: built-in meaning-based matcher (banking glossary, learns from approved mappings). AI model for the remaining hard cases — roadmap item 17 |
| [AI-07](../use-cases/ai/AI-07-auto-detect-schema-changes/usecase.yaml) | Auto-detect schema changes | ⬜ Roadmap | Partner payment (JSON), version 1 and version 2 → Change report (JSON) | — | Comparing live traffic against the approved format and proposing changes — roadmap item 17 |
| [AI-08](../use-cases/ai/AI-08-auto-generate-transformation-rules/usecase.yaml) | Auto-generate transformation rules | ⬜ Roadmap | Sample source and target → Proposed mapping rules (YAML) | — | Rule suggestions beyond today's upper-case and date hints — roadmap item 17 |
| [AI-09](../use-cases/ai/AI-09-auto-fix-broken-integrations/usecase.yaml) | Auto-fix broken integrations | ⬜ Roadmap | Failed messages and their errors → Proposed config change (maker-checker) | — | Diagnosing failures and drafting a fix for approval — roadmap items 17 and 18 |
| [AI-10](../use-cases/ai/AI-10-auto-suggest-data-quality-corrections/usecase.yaml) | Auto-suggest data quality corrections | 🟡 Ready with gaps | Your format (sample, XSD or mapping sheet) → Gap report with suggested fixes | — | Today: Format directory → Compare flags type, length, code and pattern problems and suggests fixes such as upper-casing; AI suggestions — roadmap item 17 |

## What the roadmap unlocks

| Gap | Use cases |
|---|---|
| Roadmap 15 · Database, ERP, marketplace and IoT connectors | 15: RET-02, BNK-10, HLT-20, LOG-02, LOG-08, LOG-13, MFG-16, MFG-17, MFG-18, MFG-19, MFG-20, GOV-01, GOV-06, SAS-01, SAS-07 |
| Roadmap 16 · Enrichment (reference tables, live lookups) | 8: RET-12, HLT-09, HLT-11, HLT-16, HLT-17, LOG-08, MFG-06, SAS-10 |
| Roadmap 17 · AI-assisted mapping and document understanding | 14: RET-18, BNK-09, HLT-07, GOV-02, AI-01, AI-02, AI-03, AI-04, AI-05, AI-06, AI-07, AI-08, AI-09, AI-10 |
| Roadmap 18 · Orchestration (filtering, routing, merging, batching) | 6: RET-20, HLT-13, LOG-14, LOG-20, SAS-10, AI-09 |
| Roadmap 19 · More formats and calculations (EDI, HL7 v2, Excel, PDF, EBCDIC, arithmetic) | 30: RET-01, RET-07, RET-12, RET-13, RET-17, RET-18, BNK-05, BNK-06, BNK-09, BNK-11, BNK-16, HLT-01, HLT-02, HLT-04, HLT-07, HLT-15, HLT-18, LOG-09, LOG-19, MFG-04, MFG-05, GOV-02, GOV-05, GOV-09, SAS-04, AI-01, AI-02, AI-03, AI-04, AI-05 |
