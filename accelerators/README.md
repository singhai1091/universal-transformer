# Parley accelerators

Ready-made mappings for common bank flows, written by the Parley team. Each file holds **our own**
mapping, a **fictional** sample message and pre-written specification text. No standards content
is bundled: before use, an accelerator is checked against the format definition **your
organisation** uploaded to the format directory (for example your pain.001 XSD or your CBPR+
usage guideline), and the draft integration validates its output against that definition.

Using an accelerator creates a draft integration that still goes through maker-checker approval,
plus a specification ready for sign-off.

| File | Flow |
|---|---|
| `legacy-json-to-pain001.yaml` | Channel / ERP bulk payment (JSON) → ISO 20022 pain.001.001.09 |
| `legacy-csv-to-pain001.yaml` | Payments file (CSV) → ISO 20022 pain.001.001.09 |
| `pain002-to-json-status.yaml` | ISO 20022 pain.002 status report → simple JSON status |
| `camt053-to-json-ledger.yaml` | ISO 20022 camt.053 statement → JSON ledger entries |
| `mt103-to-pacs008.yaml` | SWIFT MT103 → ISO 20022 pacs.008.001.08 |
| `pacs008-to-mt103.yaml` | ISO 20022 pacs.008.001.08 → SWIFT MT103 |
| `mt940-to-camt053.yaml` | SWIFT MT940 → ISO 20022 camt.053.001.08 |

Regional schemes (Singapore FAST / MEPS+, India NEFT / RTGS / UPI) publish their message usage
guidelines to member banks. Start from the pain.001 / pacs.008 accelerators, upload your scheme's
guideline to the format directory, and use **Compare** to see and close the gaps.
