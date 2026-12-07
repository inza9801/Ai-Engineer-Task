# Care Guide invoice evaluation fixtures

This is a synthetic, labeled dataset for later extraction, validation, duplicate,
and failure-scenario evaluation. No application tests or Ollama processing are
performed when generating it.

The corpus contains 41 processable documents with 53 expected invoices:

- Five single-invoice examples each for PDF, JPG, PNG, TIFF, XLSX, XLS, and CSV.
- Two three-page digital PDFs and two three-page image-scanned PDFs.
- Two three-sheet XLSX workbooks.
- Eight failure cases: corrupt PDF/image/workbooks/CSV, empty CSV, unsupported
  text file, and a password-protected PDF.

The single-file cases include one, two, and three missing required values, plus
tax-rate, line-amount, subtotal, and total mismatches. The multi-page and
multi-sheet examples repeat those cases. A few raster and scanned-page examples
have mild blur while keeping the printed text legible. Two duplicate groups
contain matching invoices represented in different file formats.

`ground_truth.json` lists each file and expected invoice unit, normalized field
values, missing fields, expected validation error codes/fields, duplicate group,
and expected failure status where applicable. Duplicate detection is
order-dependent; the manifest groups duplicates rather than assuming which file
will be processed first.

To regenerate the files from the repository root, install the backend
requirements and the XLS writer dependency, then run:

```powershell
python -m pip install -r backend/requirements.txt
python -m pip install -r tests/invoice_evaluation/generator-requirements.txt
python tests/invoice_evaluation/generate_dataset.py
```

The fixtures are synthetic and intended for offline evaluation. `XLS` writer
support is needed only to regenerate the corpus; reading the included XLS file
uses the existing backend dependencies.

## Run the evaluation

With Ollama running, the configured model available, and Tesseract installed
at the application's configured path, run this from the repository root:

```powershell
python tests/invoice_evaluation/evaluate_dataset.py
```

The runner first executes the automated pytest suite, then performs real OCR,
spreadsheet parsing, Ollama extraction, and validation against the fixture set.
It does not upload documents or write records to MongoDB. Since each PDF page
and Excel worksheet is extracted separately, the live model stage can take
several minutes. Results are saved as `evaluation_report.md`,
`evaluation_results.json`, and `automated_test_results.txt`.
