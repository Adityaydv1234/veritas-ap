# Veritas AP evaluation (extraction mode)

Generated 2026-11-11T14:55:17+00:00. 20 labelled invoices.

Extraction: openai / gpt-4.1

| Metric | Result |
|---|---|
| Decision accuracy | 100.0% |
| Exact rule-set match | 100.0% |
| Rule precision / recall | 100.0% / 100.0% |
| False approvals (the costly error) | 0 [] |
| False holds (extra human work) | 0 [] |
| Duplicate recall | 2/2; false positives [] |
| Time per invoice | avg 2026 ms, max 7798 ms |

## Extraction field accuracy

| Field | Accuracy |
|---|---|
| vendor_name | 100.0% |
| invoice_number | 100.0% |
| invoice_date | 100.0% |
| po_reference | 100.0% |
| currency | 100.0% |
| total | 100.0% |
| bank_account | 100.0% |
| line_items | 100.0% |
| tax_mode | 100.0% |

## Per invoice

| ID | Scenario | Expected | Got | Rules | OK |
|---|---|---|---|---|---|
| F01 | Happy path: full clean invoice | APPROVED | APPROVED | - | yes |
| F02 | Legitimate partial billing against a shared PO | APPROVED | APPROVED | - | yes |
| F03 | Tax-inclusive prices + vendor alias on invoice | APPROVED | APPROVED | VENDOR_002 | yes |
| F04 | CASE D: unit prices swapped, invoice total unchanged | REVIEW | REVIEW | ITEM_005 | yes |
| F05 | CASE B: bank account differs from vendor master | BLOCKED | BLOCKED | BANK_001 | yes |
| F06 | CASE C: cumulative billing exceeds goods received (three-way) | REVIEW | REVIEW | GRN_001 | yes |
| F07 | CASE A: scanned invoice, no PO number, two plausible POs | REVIEW | REVIEW | MATCH_007 | yes |
| F08 | Reformatted duplicate (INV 0042, new layout, new PDF) | BLOCKED | BLOCKED | DUP_003 | yes |
| F09 | Exact PDF re-upload of an already processed invoice | BLOCKED | BLOCKED | DUP_001 | yes |
| F10 | Vendor not approved | BLOCKED | BLOCKED | VENDOR_001 | yes |
| F11 | Invoice number missing | REVIEW | REVIEW | DOC_006 | yes |
| F12 | Printed total does not equal lines plus tax | REVIEW | REVIEW | TAX_004 | yes |
| F13 | Price variance inside tolerance (1.5%) | APPROVED | APPROVED | - | yes |
| F14 | Price variance outside tolerance (6%) | REVIEW | REVIEW | ITEM_005 | yes |
| F15 | Invoice dated before the PO | REVIEW | REVIEW | DATE_008 | yes |
| F16 | Billed quantity exceeds ordered quantity | REVIEW | REVIEW | GRN_001, PO_002 | yes |
| F17 | Invoice currency differs from PO | REVIEW | REVIEW | CURR_009 | yes |
| F18 | Invoice bills an item that is not on the PO | REVIEW | REVIEW | ITEM_006 | yes |
| F19 | PO reference mistyped; inferred from line items | REVIEW | REVIEW | MATCH_008 | yes |
| F20 | Final invoice that legitimately completes a PO | APPROVED | APPROVED | - | yes |
