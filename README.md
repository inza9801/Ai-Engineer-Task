# DocuNexus

DocuNexus is a local document-intelligence workspace for PDF, image, Excel, and CSV invoice processing. It normalizes every supported format into one invoice schema, validates financial calculations dynamically, stores results in MongoDB, and supports keyword and semantic search.

## Structure

- `backend/` - FastAPI API, document processors, Ollama provider, validation and MongoDB services
- `frontend/` - React/Vite document, review and search interface
- `ai_agent/` - Ollama prompts and provider configuration
- `tests/` - parser and validation tests
- `storage/uploads/` - original uploaded files

## Prerequisites

- MongoDB Community Server on `mongodb://127.0.0.1:27017`
- Ollama with `qwen2.5:3b` and `nomic-embed-text:latest`
- Tesseract OCR
- Python 3.11+ and Node.js 20+

## Setup

```powershell
winget install --id UB-Mannheim.TesseractOCR
ollama pull qwen2.5:3b
ollama pull nomic-embed-text

cd backend
python -m pip install -r requirements.txt
cd ..
npm --prefix frontend install

# Start MongoDB as an installed Windows service, or run mongod.
```

### Admin authentication

The application has no public registration or default password. Configure one
administrator before starting the API:

1. In `backend`, run `python -m app.core.security`; enter and confirm a password
   of at least 12 characters, then copy the printed password hash.
2. Add `ADMIN_USERNAME`, the printed `ADMIN_PASSWORD_HASH`, and a fresh random
   `AUTH_SECRET_KEY` to the repository `.env`. Generate the signing key with
   `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
3. Keep `AUTH_COOKIE_SECURE=false` only for local HTTP development. Set
   `APP_ENV=production` and `AUTH_COOKIE_SECURE=true` behind HTTPS in production.
   Set `CORS_ORIGINS` to the exact trusted frontend origin(s); wildcard origins
   are rejected. Never commit `.env` or share its values.

The workspace and all document, search, invoice, and preview APIs require an
authenticated admin session. Sessions use expiring, HttpOnly, SameSite cookies,
CSRF checks for state-changing requests, and a login limited to five failed
attempts per client IP in a 15-minute window. Uploads are limited to 100 MiB
per file by default.

## Run

Terminal 1 - API:

```powershell
cd backend
python -m uvicorn app.main:app --reload
```

Terminal 2 - background document worker:

```powershell
cd backend
python -m app.core.worker
```

Terminal 3 - frontend:

```powershell
cd frontend
npm run dev
```

Open `http://localhost:5173`. API documentation is at `http://localhost:8000/docs`.
Keep the worker running to process queued uploads; MongoDB stores the queue so
uploads can be accepted by the API before OCR and AI extraction finish. Run one
worker instance; it re-queues interrupted jobs when it starts.

## Processing design

- Digital PDFs use PyMuPDF text extraction; scanned pages fall back to Tesseract OCR through `pytesseract`, page by page. Each non-empty PDF page and each non-empty Excel worksheet is sent to Ollama separately and must produce exactly one invoice. Inputs over 30,000 characters fail with a clear error instead of being silently truncated.
- Uploads are streamed to disk and queued in MongoDB. A separate worker process claims queued documents and performs OCR, AI extraction, validation, and indexing without blocking API requests. Re-uploading identical file bytes creates a separate document; after extraction, duplicate invoice records are matched and flagged across same-type and cross-type uploads.
- Deleting a document removes its original file, extracted invoices, processing history, and semantic-index entries, and clears duplicate-review links from remaining invoices. Documents actively processing must finish before they can be deleted.
- The review interface updates and deletes individual invoices. Deleting an invoice preserves its original uploaded file and other invoices, removes its semantic-index entry, clears duplicate-review links, and refreshes the affected review statuses. When the last invoice is deleted, the source file is retained but its empty document entry is hidden from the workspace.
- Failed documents with no extracted invoices can be deleted from their review drawer; this removes the original file and processing history.
- OCR images are EXIF-corrected, converted to grayscale, enlarged when small, contrast-adjusted, denoised, and deskewed when the text-line alignment improves.
- OCR text and serialized CSV contents are sent to Ollama for semantic extraction into one invoice schema; each non-empty XLS/XLSX worksheet is extracted as a separate invoice, while CSV files may contain multiple invoices.
- The extraction prompt maps alternate labels (for example Vendor, Bill Ref, VAT, and Gross), preserves missing values as `null`, and marks uncertain fields for review.
- Invalid, empty, unsupported, or password-protected documents are marked failed with an error and processing-history entry; failures are isolated per document so batch uploads continue.
- Validation flags missing invoice fields, tax rate, and itemized lines, plus non-negative quantities and invoice tax, and positive subtotal, total, unit-price, and line-amount rules. Fractional quantities are allowed. Line-item multiplication, subtotals, totals, and tax rates are checked, and related invoice mismatches are stored for manual review.
- The review drawer shows a fit-to-pane source preview beside editable extracted fields, lists each finding with expected and extracted values where applicable, and supports per-invoice correction, deletion, and approval.
- Documents expose extraction status separately from validation status: `pending_review` means the extracted record passed checks but still awaits a human decision; `requires_review` means missing, uncertain, duplicate, or inconsistent data needs verification/correction; `approved` means a reviewer accepted it.
- The original-file preview endpoint renders PDFs as paginated page images, normalizes JPG/PNG/TIFF and other supported images for preview, and shows spreadsheet sheets as responsive HTML tables.
- PDF pages and image/TIFF frames are rendered as a custom paginated image preview instead of opening the browser's PDF viewer; spreadsheet previews remain readable HTML tables.
- Keyword search checks the original filename (with or without its extension), invoice number, date, supplier, customer, currency, and every line-item description; explicit filters can narrow by invoice number, date, supplier, or customer. Keyword and semantic results include source-file date and size.
- Semantic search uses a persistent ChromaDB vector collection with Ollama embeddings. During processing, the AI produces separate, search-only industry hints and per-line-item product types and related terms from supplier, customer, and item descriptions. These hints never alter extracted invoice facts. Existing records are enriched and indexed on the first semantic search after deployment.

## Main APIs

- `POST /api/documents/upload`
- `GET /api/documents/`
- `GET /api/documents/{id}`
- `DELETE /api/documents/{id}`
- `POST /api/documents/{id}/reprocess`
- `POST /api/auth/login`
- `GET /api/auth/me`
- `POST /api/auth/logout`
- `GET /api/search?q=&invoice_number=&invoice_date=&supplier=&customer=&semantic=false`
- `GET /api/search?q=&semantic=true`
- `GET /api/invoices/{id}`
- `PUT /api/invoices/{id}`
- `DELETE /api/invoices/{id}`

## Tests

```powershell
cd backend
python -m pytest -q ..\tests
```

ChromaDB's local persistent files are stored under `storage/chroma/` by default. Set `CHROMA_DIR` to override that location.
