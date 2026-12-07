import hashlib
import html
import io
import logging
import mimetypes
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated

import fitz
import pandas as pd
from bson import ObjectId
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from PIL import Image, ImageOps

from app.core.config import MAX_UPLOAD_BYTES, UPLOAD_DIR
from app.core.database import documents, invoices, processing_history
from app.core.security import require_admin
from app.schemas.invoice import Invoice
from app.services.search_service import SemanticIndexError, remove_invoice_from_index
from app.services.validation_service import add_related_review_errors, validate_invoice


router = APIRouter(
    prefix="/api/documents",
    tags=["documents"],
    dependencies=[Depends(require_admin)],
)
ALLOWED = {".pdf", ".jpg", ".jpeg", ".png", ".tiff", ".tif", ".xlsx", ".xls", ".csv", ".bmp", ".webp"}
logger = logging.getLogger(__name__)


def safe_document(document):
    document["_id"] = str(document["_id"])
    document["invoice_ids"] = [str(item) for item in document.get("invoice_ids", [])]
    return document


def stored_file_path(document) -> Path:
    root = UPLOAD_DIR.resolve()
    path = Path(document["storage_path"]).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(404, "Original document not found")
    return path


def spreadsheet_preview(filename: str, path: Path, document_id: str) -> str:
    if path.suffix.lower() == ".csv":
        sheets = {"CSV data": pd.read_csv(path, dtype=str, keep_default_na=False, header=None)}
    else:
        sheets = pd.read_excel(path, sheet_name=None, header=None, dtype=str)
    sections = []
    for sheet_name, frame in sheets.items():
        rows = frame.iloc[:250, :30].fillna("").values.tolist()
        table_rows = "".join(
            "<tr>" + "".join(f"<td>{html.escape(str(value))}</td>" for value in row) + "</tr>"
            for row in rows
        )
        sections.append(
            f"<h2>{html.escape(str(sheet_name))}</h2><table>{table_rows}</table>"
        )
    content = "".join(sections) or "<p>The spreadsheet contains no visible cells.</p>"
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>{html.escape(filename)}</title><style>"
        "body{font:14px Segoe UI,sans-serif;color:#172033;padding:16px}"
        "h1{font-size:18px}h2{font-size:15px;margin-top:24px}"
        "table{border-collapse:collapse;max-width:100%;margin-bottom:20px}"
        "td{border:1px solid #dbe3ed;padding:6px;max-width:260px;overflow-wrap:anywhere}"
        "a{color:#1677ff}</style></head><body>"
        f"<h1>Original spreadsheet: {html.escape(filename)}</h1>"
        "<p>Showing up to 250 rows and 30 columns per sheet. "
        f"<a href='/api/documents/{html.escape(document_id)}/file'>Download original file</a></p>"
        f"{content}</body></html>"
    )


def rendered_preview(path: Path, page_number: int) -> tuple[bytes, int]:
    suffix = path.suffix.lower()
    if page_number < 1:
        raise IndexError("Preview page is out of range.")
    if suffix == ".pdf":
        with fitz.open(path) as pdf:
            if pdf.needs_pass:
                raise ValueError("Password-protected PDFs cannot be previewed.")
            page_count = len(pdf)
            if page_number > page_count:
                raise IndexError("Preview page is out of range.")
            pixmap = pdf[page_number - 1].get_pixmap(
                matrix=fitz.Matrix(1.5, 1.5),
                alpha=False,
            )
            return pixmap.tobytes("png"), page_count

    with Image.open(path) as source:
        page_count = getattr(source, "n_frames", 1)
        if page_number > page_count:
            raise IndexError("Preview page is out of range.")
        source.seek(page_number - 1)
        image = ImageOps.exif_transpose(source.copy())
        image.thumbnail((2400, 3200), Image.Resampling.LANCZOS)
        if "A" in image.getbands():
            rgba = image.convert("RGBA")
            normalized = Image.new("RGB", rgba.size, "white")
            normalized.paste(rgba, mask=rgba.getchannel("A"))
        else:
            normalized = image.convert("RGB")
        output = io.BytesIO()
        normalized.save(output, format="PNG", optimize=True)
        return output.getvalue(), page_count


def preview_page_count(path: Path) -> int:
    if path.suffix.lower() == ".pdf":
        with fitz.open(path) as pdf:
            if pdf.needs_pass:
                raise ValueError("Password-protected PDFs cannot be previewed.")
            return len(pdf)
    with Image.open(path) as image:
        return getattr(image, "n_frames", 1)


def image_preview(filename: str, document_id: str, page_number: int, page_count: int) -> str:
    previous = (
        f"<a class='page-button' href='?page={page_number - 1}' aria-label='Previous page'>"
        "Previous</a>"
        if page_number > 1
        else "<span class='page-button disabled'>Previous</span>"
    )
    following = (
        f"<a class='page-button' href='?page={page_number + 1}' aria-label='Next page'>"
        "Next</a>"
        if page_number < page_count
        else "<span class='page-button disabled'>Next</span>"
    )
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>{html.escape(filename)}</title><style>"
        "body{background:#f2f5fa;color:#1c2940;font:14px Segoe UI,sans-serif;margin:0}"
        ".toolbar{align-items:center;background:#fff;border-bottom:1px solid #e1e7f0;"
        "display:flex;gap:12px;justify-content:space-between;padding:12px 16px;position:sticky;top:0}"
        ".filename{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}"
        ".actions{align-items:center;display:flex;flex:none;gap:8px}"
        ".page-button,.download{background:#f4f6fb;border:1px solid #dfe5ef;border-radius:7px;"
        "color:#425575;padding:7px 10px;text-decoration:none}"
        ".disabled{opacity:.45}.counter{color:#73819a;font-size:12px;white-space:nowrap}"
        "main{align-items:center;box-sizing:border-box;display:flex;height:calc(100vh - 52px);"
        "justify-content:center;overflow:auto;padding:12px}"
        "img{background:#fff;box-shadow:0 6px 24px #17233b20;height:100%;max-height:100%;"
        "max-width:100%;object-fit:contain;width:100%}"
        "@media(max-width:480px){.toolbar{align-items:flex-start;flex-direction:column}.actions{width:100%;"
        "justify-content:space-between}main{padding:10px}}"
        "</style></head><body>"
        "<header class='toolbar'>"
        f"<span class='filename' title='{html.escape(filename, quote=True)}'>{html.escape(filename)}</span>"
        "<nav class='actions' aria-label='Preview controls'>"
        f"{previous}<span class='counter'>Page {page_number} of {page_count}</span>{following}"
        f"<a class='download' href='/api/documents/{html.escape(document_id)}/file'>Download original</a>"
        "</nav></header><main>"
        f"<img src='/api/documents/{html.escape(document_id)}/preview/pages/{page_number}' "
        f"alt='Page {page_number} of {html.escape(filename, quote=True)}'>"
        "</main></body></html>"
    )


def preview_unavailable(filename: str, document_id: str, reason: str) -> str:
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>{html.escape(filename)}</title><style>"
        "body{align-items:center;background:#f2f5fa;color:#26334c;display:flex;"
        "font:14px Segoe UI,sans-serif;justify-content:center;min-height:90vh;margin:0;padding:16px}"
        "main{background:#fff;border:1px solid #e1e7f0;border-radius:12px;max-width:440px;padding:24px}"
        "h1{font-size:18px;margin:0 0 8px}p{color:#73819a;line-height:1.55}"
        "a{background:#4263eb;border-radius:7px;color:#fff;display:inline-block;"
        "padding:9px 13px;text-decoration:none}</style></head><body><main>"
        "<h1>Preview unavailable</h1>"
        f"<p>{html.escape(reason)}</p><p>{html.escape(filename)}</p>"
        f"<a href='/api/documents/{html.escape(document_id)}/file'>Download original</a>"
        "</main></body></html>"
    )


@router.post("/upload")
async def upload(files: list[UploadFile] = File(...)):
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    uploaded = []
    for file in files:
        filename = file.filename or "unnamed"
        suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        failure = None
        if suffix not in ALLOWED:
            failure = f"Unsupported file type: {suffix or 'no extension'}"

        stored_name = f"{uuid.uuid4().hex}{suffix}"
        path = UPLOAD_DIR / stored_name
        hasher = hashlib.sha256()
        size_bytes = 0
        too_large = False
        with path.open("wb") as stored_file:
            while content := await file.read(1024 * 1024):
                if size_bytes + len(content) > MAX_UPLOAD_BYTES:
                    too_large = True
                    break
                stored_file.write(content)
                hasher.update(content)
                size_bytes += len(content)
        if too_large:
            path.unlink(missing_ok=True)
            limit = (
                f"{MAX_UPLOAD_BYTES / (1024 * 1024):g} MiB"
                if MAX_UPLOAD_BYTES >= 1024 * 1024
                else f"{MAX_UPLOAD_BYTES} bytes"
            )
            raise HTTPException(
                413,
                f"{filename} exceeds the {limit} upload limit.",
            )
        if not size_bytes and failure is None:
            failure = "Uploaded file is empty"

        digest = hasher.hexdigest()
        now = datetime.now(timezone.utc)
        document = {
            "filename": filename,
            "file_type": suffix.lstrip("."),
            "size_bytes": size_bytes,
            "sha256": digest,
            "storage_path": str(path),
            "status": "failed" if failure else "queued",
            "validation_status": "requires_review" if failure else "pending_review",
            "created_at": now,
            "updated_at": now,
            "failure": failure,
        }
        if failure:
            document["processed_at"] = now
        result = await documents.insert_one(document)
        document_id = str(result.inserted_id)
        if failure:
            await processing_history.insert_one({
                "document_id": result.inserted_id,
                "event": "processing_failed",
                "started_at": now,
                "finished_at": now,
                "error": failure,
            })
        uploaded.append({
            "id": document_id,
            "filename": filename,
            "status": document["status"],
            "failure": failure,
        })
    return {"uploaded": uploaded, "accepted": len(uploaded)}


@router.get("/")
async def list_documents(status: str | None = None, limit: int = 100):
    query = {"hidden_from_workspace": {"$ne": True}}
    if status:
        query["status"] = status
    cursor = documents.find(query).sort("created_at", -1).limit(min(limit, 500))
    return [safe_document(item) async for item in cursor]


@router.get("/{document_id}")
async def get_document(document_id: str):
    try:
        oid = ObjectId(document_id)
    except Exception:
        raise HTTPException(404, "Document not found")
    document = await documents.find_one({"_id": oid})
    if not document:
        raise HTTPException(404, "Document not found")
    invoice_records = await invoices.find({"document_id": oid}).to_list(length=100)
    for record in invoice_records:
        record["_id"] = str(record["_id"])
        record["document_id"] = str(record["document_id"])
    result = safe_document(document)
    result["invoices"] = invoice_records
    result["history"] = [
        {**item, "_id": str(item["_id"]), "document_id": str(item["document_id"])}
        async for item in processing_history.find({"document_id": oid}).sort("started_at", 1)
    ]
    return result


@router.get("/{document_id}/file")
async def get_original_file(document_id: str):
    try:
        oid = ObjectId(document_id)
    except Exception:
        raise HTTPException(404, "Document not found")
    document = await documents.find_one({"_id": oid})
    if not document:
        raise HTTPException(404, "Document not found")
    path = stored_file_path(document)
    media_type = mimetypes.guess_type(document.get("filename", path.name))[0]
    return FileResponse(
        path,
        media_type=media_type or "application/octet-stream",
        filename=document.get("filename", path.name),
    )


@router.get("/{document_id}/preview/pages/{page_number}")
async def preview_page(document_id: str, page_number: int):
    try:
        oid = ObjectId(document_id)
    except Exception:
        raise HTTPException(404, "Document not found")
    document = await documents.find_one({"_id": oid})
    if not document:
        raise HTTPException(404, "Document not found")
    path = stored_file_path(document)
    try:
        image, page_count = rendered_preview(path, page_number)
    except IndexError as exc:
        raise HTTPException(404, str(exc)) from exc
    except (OSError, ValueError, fitz.FileDataError, Image.DecompressionBombError) as exc:
        logger.exception("Could not render preview page for document %s", document_id)
        raise HTTPException(422, f"Preview is unavailable: {exc}") from exc
    return Response(
        image,
        media_type="image/png",
        headers={"X-Preview-Page-Count": str(page_count)},
    )


@router.get("/{document_id}/preview")
async def preview_original_file(document_id: str, page: Annotated[int, Query(ge=1)] = 1):
    try:
        oid = ObjectId(document_id)
    except Exception:
        raise HTTPException(404, "Document not found")
    document = await documents.find_one({"_id": oid})
    if not document:
        raise HTTPException(404, "Document not found")
    path = stored_file_path(document)
    suffix = path.suffix.lower()
    if suffix in {".csv", ".xls", ".xlsx"}:
        try:
            response = HTMLResponse(spreadsheet_preview(document["filename"], path, document_id))
        except Exception as exc:
            logger.exception("Could not render spreadsheet preview for document %s", document_id)
            response = HTMLResponse(
                "<!doctype html><html><body><h1>Spreadsheet preview unavailable</h1>"
                f"<p>{html.escape(str(exc))}</p><a href='/api/documents/{document_id}/file'>"
                "Download original file</a></body></html>",
                status_code=200,
            )
        response.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'"
        return response
    if suffix in {".pdf", ".jpg", ".jpeg", ".png", ".tiff", ".tif", ".bmp", ".webp"}:
        try:
            page_count = preview_page_count(path)
            if page > page_count:
                raise IndexError("Preview page is out of range.")
        except IndexError as exc:
            raise HTTPException(404, str(exc)) from exc
        except (OSError, ValueError, fitz.FileDataError, Image.DecompressionBombError) as exc:
            logger.exception("Could not render document preview for %s", document_id)
            response = HTMLResponse(
                preview_unavailable(document.get("filename", path.name), document_id, str(exc)),
                status_code=422,
            )
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; style-src 'unsafe-inline'"
            )
            return response
        response = HTMLResponse(image_preview(
            document.get("filename", path.name),
            document_id,
            page,
            page_count,
        ))
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'"
        )
        return response
    raise HTTPException(415, "Preview is not available for this file type")


@router.post("/{document_id}/reprocess")
async def reprocess(document_id: str):
    try:
        oid = ObjectId(document_id)
    except Exception:
        raise HTTPException(404, "Document not found")
    if not await documents.find_one({"_id": oid}):
        raise HTTPException(404, "Document not found")
    await documents.update_one({"_id": oid}, {"$set": {
        "status": "queued",
        "validation_status": "pending_review",
        "failure": None,
        "hidden_from_workspace": False,
    }})
    return {"id": document_id, "status": "queued"}


@router.delete("/{document_id}")
async def delete_document(document_id: str):
    try:
        oid = ObjectId(document_id)
    except Exception:
        raise HTTPException(404, "Document not found")
    document = await documents.find_one({"_id": oid})
    if not document:
        raise HTTPException(404, "Document not found")
    if document.get("status") == "processing":
        raise HTTPException(409, "Wait for processing to finish before deleting this document.")

    storage_path = Path(document.get("storage_path", "")).resolve()
    if not storage_path.is_relative_to(UPLOAD_DIR.resolve()):
        raise HTTPException(500, "Stored document path is outside the upload directory.")

    if document.get("status") != "deleting":
        result = await documents.update_one(
            {"_id": oid, "status": {"$ne": "processing"}},
            {"$set": {"status": "deleting", "updated_at": datetime.now(timezone.utc)}},
        )
        if result.modified_count == 0:
            current = await documents.find_one({"_id": oid})
            if not current or current.get("status") != "deleting":
                raise HTTPException(409, "The document started processing. Try deleting it again later.")

    target_invoices = await invoices.find({"document_id": oid}).to_list(length=None)
    target_invoice_ids = [str(record["_id"]) for record in target_invoices]
    changed_document_ids = set()
    if target_invoice_ids:
        related_cursor = invoices.find({
            "cross_document_comparisons.invoice_id": {"$in": target_invoice_ids},
        })
        async for related in related_cursor:
            comparisons = [
                comparison
                for comparison in related.get("cross_document_comparisons", [])
                if comparison.get("invoice_id") not in target_invoice_ids
            ]
            validation = validate_invoice(Invoice.model_validate(related["extracted"]))
            add_related_review_errors(validation, comparisons)
            if validation["requires_manual_review"]:
                review_status = "requires_review"
            elif related.get("review_status") == "approved":
                review_status = "approved"
            else:
                review_status = "pending_review"
            await invoices.update_one(
                {"_id": related["_id"]},
                {"$set": {
                    "cross_document_comparisons": comparisons,
                    "validation": validation,
                    "review_status": review_status,
                }},
            )
            changed_document_ids.add(related["document_id"])

    for invoice_id in target_invoice_ids:
        try:
            await remove_invoice_from_index(invoice_id)
        except SemanticIndexError as exc:
            raise HTTPException(503, str(exc)) from exc

    await invoices.delete_many({"document_id": oid})
    await processing_history.delete_many({"document_id": oid})
    if storage_path.is_file():
        try:
            storage_path.unlink()
        except OSError as exc:
            logger.exception("Could not remove uploaded file for document %s", document_id)
            raise HTTPException(500, "Could not remove the original file. Retry deletion.") from exc

    await documents.delete_one({"_id": oid})

    for changed_document_id in changed_document_ids:
        related_records = await invoices.find(
            {"document_id": changed_document_id}
        ).to_list(length=None)
        if any(
            record.get("validation", {}).get("requires_manual_review")
            for record in related_records
        ):
            status = "requires_review"
        elif related_records and all(
            record.get("review_status") == "approved"
            for record in related_records
        ):
            status = "approved"
        else:
            status = "pending_review"
        await documents.update_one(
            {"_id": changed_document_id},
            {"$set": {"validation_status": status}},
        )

    return {"id": document_id, "deleted": True}
