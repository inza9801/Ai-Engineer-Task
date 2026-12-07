# Care Guide

Care Guide is a local document-intelligence workspace for PDF, image, Excel, and CSV invoice processing. It normalizes every supported format into one invoice schema, validates financial calculations dynamically, stores results in MongoDB, and supports keyword and semantic search.

## Structure

- `backend/` - FastAPI API, document processors, Ollama provider, validation and MongoDB services
- `backend/app/services/search/` - focused semantic-search enrichment, document context, indexing, and query modules; `search_service.py` re-exports the service API
- `frontend/` - React/Vite document, review and search interface
- `ai_agent/` - Ollama prompts and provider configuration
- `tests/` - parser and validation tests
- `storage/uploads/` - original uploaded files

## Prerequisites

- Git
- Python 3.11 or newer
- Node.js 20.19 or newer, or 22.12 or newer (required by the locked Vite toolchain)
- MongoDB Community Server, listening at `mongodb://127.0.0.1:27017`
- Ollama, listening at `http://127.0.0.1:11434`
- Tesseract OCR executable for scanned PDFs and images

The Python and JavaScript package manifests install application libraries only.
They do **not** install Python, Node.js, MongoDB Server, Ollama, Ollama models,
or the Tesseract executable. Install those separately using their official
installers/package managers:

- [Python](https://www.python.org/downloads/) and [Node.js](https://nodejs.org/en/download/)
- [MongoDB Community Server](https://www.mongodb.com/try/download/community)
- [Ollama](https://ollama.com/download)
- Windows Tesseract: `winget install --id UB-Mannheim.TesseractOCR`
- Ubuntu/Debian Tesseract: `sudo apt install tesseract-ocr`
- macOS Tesseract: `brew install tesseract`

`pytesseract` in `backend/requirements.txt` is only the Python wrapper; OCR also
requires the Tesseract program. The app searches `PATH` for `tesseract` and
checks the standard Windows installer path. If it is installed elsewhere, set
`TESSERACT_CMD` to the executable path in `.env`.

## Fresh setup

Commands below use Windows PowerShell. Install Git, Python, Node.js, MongoDB,
Ollama, and Tesseract first. Start MongoDB and Ollama, then from the repository
root:

```powershell
# Create the local environment file; it is ignored by Git.
Copy-Item .env.example .env

# Create and activate an isolated Python environment.
py -3.11 -m venv backend\.venv
.\backend\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r backend\requirements.txt

# Install exact frontend dependencies from the committed lockfile.
npm ci --prefix frontend

# Download the LLM and embedding models used by the app.
ollama pull qwen2.5:3b
ollama pull nomic-embed-text:latest
ollama list
```

The MongoDB Windows installer can register MongoDB as a service. Check it with
`Get-Service MongoDB`; if it is stopped, start it from an elevated PowerShell
with `Start-Service MongoDB`. The Ollama desktop app normally starts its local
server. If it is not running, start `ollama serve` in a separate terminal and
leave that terminal open.

If PowerShell blocks virtual-environment activation, allow it for the current
terminal with `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`, then
activate again. You can also use the environment's Python directly at
`backend\.venv\Scripts\python.exe`.

For Linux/macOS, use the platform's Python, Node.js, MongoDB, Ollama, and
Tesseract installers. The equivalent application dependency setup from the
repository root is:

```sh
cp .env.example .env
python3 -m venv backend/.venv  # use Python 3.11 or newer
source backend/.venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r backend/requirements.txt
npm ci --prefix frontend
ollama pull qwen2.5:3b
ollama pull nomic-embed-text:latest
```

On Linux, start the MongoDB service with `sudo systemctl start mongod` if it is
not already running. Start `ollama serve` if Ollama is not managed as a service.
On macOS, start MongoDB and Ollama using the service method used by their
installers. In each backend terminal, activate with
`source .venv/bin/activate` after changing into `backend`. MongoDB and Ollama
must be running before starting the API and worker.

### MongoDB database and collections

You do not need to create the database or collections manually. The root
`.env.example` sets `MONGO_DB=Care_Guide` and the matching URI path
`/Care_Guide`; copying it to `.env` keeps those defaults. The product name is
“Care Guide,” while the MongoDB database uses `Care_Guide` because MongoDB
database names cannot contain spaces.
When the API starts, it creates the required indexes for the `documents`
collection, and MongoDB creates the database and collection as needed.
The `invoices` and `processing_history` collections are created automatically
when the app first writes records to them.

The app uses these MongoDB collections:

- `documents` - uploaded-file records and processing status
- `invoices` - extracted invoice data and review state
- `processing_history` - document processing events and errors

To use a different database name, change `MONGO_DB` in the repository-root
`.env` and set the matching database path in `MONGO_URI` before starting the
API and worker. The configured MongoDB user must be allowed to create
collections and indexes. Changing the database setting does not move data from
an older database; migrate it and verify the new database before switching.

### Models used

- `qwen2.5:3b` (`OLLAMA_MODEL`) extracts invoice fields and creates search hints
  and query concepts.
- `nomic-embed-text:latest` (`OLLAMA_EMBED_MODEL`) generates invoice and query
  vectors for semantic search.

Both are local Ollama models; neither is installed by `pip` or `npm`.

### Configure the admin account

The API will not start until its admin credentials and session-signing key are
configured. From the repository root, with the Python environment activated:

```powershell
Set-Location backend
python -m app.core.security
Set-Location ..
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

For Linux/macOS, run the equivalent commands:

```sh
cd backend
python -m app.core.security
cd ..
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

The first command prompts for a password of at least 12 characters and prints
its password hash. The second prints a fresh signing key. Edit the root `.env`
and replace the example values for:

- `ADMIN_USERNAME` with the login name you want
- `ADMIN_PASSWORD_HASH` with the printed hash (not the plain-text password)
- `AUTH_SECRET_KEY` with the generated signing key

Keep `.env` private and never commit it. The defaults in `.env.example` are
examples/placeholders and are not usable credentials. Other local defaults
point to MongoDB at `127.0.0.1:27017`, Ollama at `127.0.0.1:11434`, and the
frontend at `localhost:5173`. Set `MONGO_URI`, `OLLAMA_URL`, `CORS_ORIGINS`, or
other backend settings in the root `.env` if your services use different
addresses. To change the frontend API address, set `VITE_API_URL` in
`frontend/.env.local` and restart Vite. For example:

```env
VITE_API_URL=http://localhost:8000
```

These instructions run the app locally for development. For remote
production access, deploy behind HTTPS, configure the exact frontend origin
and API URL, set secure cookies, and do not expose MongoDB or Ollama publicly.

### Admin authentication

There is no public registration or default password. The generated password
hash uses PBKDF2-HMAC-SHA256 with 600,000 iterations. Keep
`AUTH_COOKIE_SECURE=false` only for local HTTP development. For production, set
`APP_ENV=production`, serve the app behind HTTPS, set `AUTH_COOKIE_SECURE=true`,
and list exact trusted frontend origins in `CORS_ORIGINS`; wildcard origins are
rejected.

The workspace and all document, search, invoice, and preview APIs require an
authenticated admin session. Sessions use expiring, HttpOnly, SameSite cookies,
CSRF checks for state-changing requests, and a login limited to five failed
attempts per client IP in a 15-minute window. Uploads are limited to 100 MiB
per file by default.

## Run

Before running, confirm MongoDB and Ollama are available and that `ollama list`
shows both required models. Open three PowerShell terminals at the repository
root. Activate the Python environment in each backend terminal.

Terminal 1 - API:

```powershell
Set-Location backend
.\.venv\Scripts\Activate.ps1
python -m uvicorn app.main:app --reload
```

Terminal 2 - background document worker:

```powershell
Set-Location backend
.\.venv\Scripts\Activate.ps1
python -m app.core.worker
```

Terminal 3 - frontend:

```powershell
Set-Location frontend
npm run dev
```

On Linux/macOS, use these commands in separate terminals from the repository
root:

```sh
# Terminal 1 - API
cd backend
source .venv/bin/activate
python -m uvicorn app.main:app --reload
```

```sh
# Terminal 2 - worker
cd backend
source .venv/bin/activate
python -m app.core.worker
```

```sh
# Terminal 3 - frontend
cd frontend
npm run dev
```

Open the frontend URL printed by Vite (normally `http://localhost:5173`) and
sign in with the admin username/password configured above. API documentation is
at `http://localhost:8000/docs`. Keep all three processes running. The worker
handles queued OCR/AI jobs; run one worker instance for this setup. It re-queues
documents left in `processing` when it starts.

### Quick checks and troubleshooting

- `python --version`, `node --version`, `ollama --version`, and
  `tesseract --version` should succeed in a terminal.
- If the API reports a MongoDB connection error, start the MongoDB service and
  verify `MONGO_URI` in `.env`.
- If Ollama requests fail, start Ollama and run both `ollama pull` commands.
- If OCR reports that Tesseract is missing, install the system executable or
  set `TESSERACT_CMD` to its full path in `.env`.
- If the API rejects browser requests, make `CORS_ORIGINS` match the exact
  frontend origin shown by Vite. The defaults allow ports 5173 and 5174.
- For a frontend build check, run `npm --prefix frontend run build`.
- For backend tests, activate the Python environment and run
  `python -m pytest -q ..\tests` from `backend`.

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
- Semantic search uses a persistent ChromaDB vector collection with Ollama embeddings. Each line item is explicitly represented as a product contained in its invoice, alongside its description, product type, and search-only related terms, to improve searches for individual products in multi-item invoices. During processing, AI-generated industry hints and per-line-item product hints never alter extracted invoice facts. A stored search-text version lets the first semantic search after a search-context change reindex existing invoices.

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
Set-Location backend
.\.venv\Scripts\Activate.ps1
python -m pytest -q ..\tests
```

ChromaDB's local persistent files are stored under `storage/Care Guide/` by
default, using the `care_guide_invoice_search` collection. Set `CHROMA_DIR` to
override that location. Semantic vectors are derived from MongoDB invoice
records; if rebuilding the Chroma index, the app can recreate it during
semantic search.
