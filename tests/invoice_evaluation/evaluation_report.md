# Invoice Dataset Evaluation

- **Run time (UTC):** 2026-12-06T18:09:48.351263+00:00
- **Dataset:** `care-guide-invoice-evaluation-v1`
- **Extraction model:** `qwen2.5:3b`
- **Automated tests:** PASS - 55 passed, 3 warnings in 13.13s

## Dataset outcomes

- Documents evaluated: 49
- Valid documents: 41
- Expected failure fixtures: 8
- Valid-document success: 41/41 (100.00%)
- Expected failures correctly rejected: 8/8 (100.00%)
- Expected document outcomes matched: 49/49 (100.00%)
- Observed failed extraction rate: 8/49 (16.33%)

## Extraction accuracy

- Exact invoice records: 44/53 (83.02%)
- Exact field matches: 680/689 (98.69%)
- Line-item count accuracy: 100.00%

| Field | Correct | Total | Accuracy |
| --- | ---: | ---: | ---: |
| `currency` | 52 | 53 | 98.11% |
| `customer_name` | 50 | 53 | 94.34% |
| `invoice_date` | 52 | 53 | 98.11% |
| `invoice_number` | 49 | 53 | 92.45% |
| `line_items.amount` | 53 | 53 | 100.00% |
| `line_items.description` | 53 | 53 | 100.00% |
| `line_items.quantity` | 53 | 53 | 100.00% |
| `line_items.unit_price` | 53 | 53 | 100.00% |
| `subtotal` | 53 | 53 | 100.00% |
| `supplier_name` | 53 | 53 | 100.00% |
| `tax` | 53 | 53 | 100.00% |
| `tax_rate` | 53 | 53 | 100.00% |
| `total` | 53 | 53 | 100.00% |

## Validation

- Error-pair precision: 98.99%
- Error-pair recall: 98.00%
- Error-pair F1: 98.49%
- True positives / false positives / false negatives: 98 / 1 / 2

## Duplicate groups

This compares extracted duplicate-group records using the application's invoice matching rules; it does not simulate database processing order.

| Group | Copies expected | All copies extracted | All copies match |
| --- | ---: | --- | --- |
| `duplicate-alpha` | 6 | True | True |
| `duplicate-beta` | 4 | True | True |

## Processing time

Measured around document parsing/OCR and Ollama extraction. It excludes upload time, queue waiting, database writes, and semantic indexing.

- Total: 1092.244 seconds
- Mean per document: 22.291 seconds
- Median per document: 20.764 seconds
- 95th percentile per document: 55.285 seconds
- Minimum / maximum: 0.000 / 60.652 seconds

## Automated tests and scope

The test suite command exited with code `0`. Full output is saved in [automated_test_results.txt](automated_test_results.txt).
The evaluation runner invokes the application's real PDF/OCR, spreadsheet, Ollama extraction, and invoice validation functions on the synthetic corpus. It does not upload documents or write evaluation records to MongoDB.
The full per-document predictions, errors, timings, and comparisons are saved in `evaluation_results.json`.
