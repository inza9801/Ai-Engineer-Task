from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import fitz
import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException, UploadFile
from PIL import Image, ImageDraw
from bson import ObjectId

from app.core import config
from app.routers import documents as documents_router
from app.services import document_service, extraction_service, worker_service


def test_tesseract_command_respects_explicit_configuration(monkeypatch):
    monkeypatch.setenv("TESSERACT_CMD", r"C:\OCR\tesseract.exe")

    assert config.find_tesseract_command() == r"C:\OCR\tesseract.exe"


def test_read_pdf_uses_text_and_ocr_across_pages(tmp_path, monkeypatch):
    pdf_path = tmp_path / "multi-page.pdf"
    pdf = fitz.open()
    pdf.new_page().insert_text((72, 72), "Digital page text")
    pdf.new_page()
    pdf.save(pdf_path)
    pdf.close()
    ocr_pages = []

    def fake_ocr(image):
        ocr_pages.append(image)
        return "Scanned page text"

    monkeypatch.setattr(document_service.pytesseract, "image_to_string", fake_ocr)

    text = document_service.read_pdf(pdf_path)

    assert "Digital page text" in text
    assert "Scanned page text" in text
    assert len(ocr_pages) == 1


def test_read_image_preprocesses_before_ocr(tmp_path, monkeypatch):
    image_path = tmp_path / "low-quality.png"
    image = Image.new("RGB", (500, 300), (210, 210, 210))
    draw = ImageDraw.Draw(image)
    for y in (70, 120, 170, 220):
        draw.text((40, y), "INVOICE TOTAL 123.45", fill=(70, 70, 70))
    image = image.rotate(3, expand=False, fillcolor=(210, 210, 210))
    image.save(image_path)
    ocr_inputs = []
    monkeypatch.setattr(
        document_service.pytesseract,
        "image_to_string",
        lambda value: ocr_inputs.append(value) or "Invoice 123",
    )

    assert document_service.read_image(image_path) == "Invoice 123"
    assert ocr_inputs[0].mode == "L"
    assert ocr_inputs[0].width > 500

    def alignment_score(value):
        value = value.copy()
        value.thumbnail((1000, 1000))
        pixels = np.asarray(value.convert("L"))
        row_density = np.sum(pixels < 130, axis=1) / pixels.shape[1]
        return np.var(row_density)

    with Image.open(image_path) as source:
        assert alignment_score(ocr_inputs[0]) > alignment_score(source)


def test_parse_spreadsheet_reads_all_nonempty_sheets(tmp_path):
    xlsx_path = tmp_path / "multiple-sheets.xlsx"
    sheet_rows = [
        [
            ["Invoice Number", "INV-ONE", None, None],
            ["Total", 110, None, None],
            ["Description", "Quantity", "Unit Price", "Line Amount"],
            ["First item", 1, 100, 100],
        ],
        [
            ["Invoice Number", "INV-TWO", None, None],
            ["Total", 220, None, None],
            ["Description", "Quantity", "Unit Price", "Line Amount"],
            ["Second item", 2, 100, 200],
        ],
    ]
    with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
        for index, rows in enumerate(sheet_rows):
            pd.DataFrame(rows).to_excel(
                writer, sheet_name=f"Invoice {index + 1}", header=False, index=False
            )
        pd.DataFrame().to_excel(writer, sheet_name="Empty", header=False, index=False)

    invoices = document_service.parse_spreadsheet(xlsx_path)

    assert [invoice.invoice_number for invoice in invoices] == ["INV-ONE", "INV-TWO"]


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("bad.pdf", b"not a PDF"),
        ("bad.png", b"not an image"),
        ("bad.xlsx", b"not an Excel workbook"),
        ("empty.csv", b""),
    ],
)
def test_malformed_document_parsers_raise_specific_errors(tmp_path, filename, content):
    path = tmp_path / filename
    path.write_bytes(content)
    expected_errors = {
        ".pdf": fitz.FileDataError,
        ".png": Image.UnidentifiedImageError,
        ".xlsx": ValueError,
        ".csv": pd.errors.EmptyDataError,
    }

    with pytest.raises(expected_errors[path.suffix]):
        if path.suffix == ".pdf":
            document_service.read_pdf(path)
        elif path.suffix == ".png":
            document_service.read_image(path)
        else:
            document_service.parse_spreadsheet(path)


def test_password_protected_pdf_is_reported(tmp_path):
    path = tmp_path / "protected.pdf"
    pdf = fitz.open()
    pdf.new_page().insert_text((72, 72), "Private")
    pdf.save(path, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner")
    pdf.close()

    with pytest.raises(ValueError, match="Password-protected"):
        document_service.read_pdf(path)


@pytest.mark.asyncio
async def test_unsupported_document_is_rejected_during_processing(tmp_path):
    with pytest.raises(ValueError, match="Unsupported file type"):
        await extraction_service.extract_invoice(tmp_path / "unsupported.txt")


@pytest.mark.asyncio
async def test_batch_upload_records_bad_files_and_still_queues_valid_files(tmp_path, monkeypatch):
    class FakeDocuments:
        def __init__(self):
            self.items = []

        async def find_one(self, query):
            return next((item for item in self.items if item["sha256"] == query["sha256"]), None)

        async def insert_one(self, item):
            item["_id"] = ObjectId()
            self.items.append(item)
            return SimpleNamespace(inserted_id=item["_id"])

    class FakeHistory:
        def __init__(self):
            self.items = []

        async def insert_one(self, item):
            self.items.append(item)

    documents = FakeDocuments()
    history = FakeHistory()

    monkeypatch.setattr(documents_router, "documents", documents)
    monkeypatch.setattr(documents_router, "processing_history", history)
    monkeypatch.setattr(documents_router, "UPLOAD_DIR", tmp_path)
    files = [
        UploadFile(filename="unsupported.txt", file=BytesIO(b"data")),
        UploadFile(filename="empty.csv", file=BytesIO(b"")),
        UploadFile(filename="valid.pdf", file=BytesIO(b"placeholder")),
        UploadFile(filename="same-content.pdf", file=BytesIO(b"placeholder")),
    ]

    response = await documents_router.upload(files)

    assert [item["status"] for item in documents.items] == [
        "failed", "failed", "queued", "queued"
    ]
    assert [item["event"] for item in history.items] == ["processing_failed", "processing_failed"]
    assert documents.items[-1]["size_bytes"] == len(b"placeholder")
    stored_paths = [
        tmp_path / Path(item["storage_path"]).name
        for item in documents.items[-2:]
    ]
    assert stored_paths[0] != stored_paths[1]
    assert [path.read_bytes() for path in stored_paths] == [b"placeholder", b"placeholder"]
    assert response["accepted"] == 4


@pytest.mark.asyncio
async def test_upload_rejects_files_over_configured_size_limit(tmp_path, monkeypatch):
    class FakeDocuments:
        async def insert_one(self, item):
            raise AssertionError("Oversized upload must not be recorded")

    monkeypatch.setattr(documents_router, "documents", FakeDocuments())
    monkeypatch.setattr(documents_router, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(documents_router, "MAX_UPLOAD_BYTES", 4)

    with pytest.raises(HTTPException) as error:
        await documents_router.upload([
            UploadFile(filename="large.csv", file=BytesIO(b"12345"))
        ])

    assert error.value.status_code == 413
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("corrupt.pdf", b"not a PDF"),
        ("corrupt.png", b"not an image"),
        ("corrupt.tiff", b"not a TIFF"),
        ("corrupt.xlsx", b"not an Excel workbook"),
        ("corrupt.xls", b"not an Excel workbook"),
        ("corrupt.csv", b"\xff\xfe"),
    ],
)
async def test_corrupt_document_failure_is_recorded(tmp_path, monkeypatch, filename, content):
    class FakeDocuments:
        def __init__(self, path, oid):
            self.path = path
            self.oid = oid
            self.updates = []

        async def find_one(self, query):
            return {"_id": self.oid, "storage_path": str(self.path)}

        async def update_one(self, query, update):
            self.updates.append(update["$set"])

    class FakeHistory:
        def __init__(self):
            self.items = []

        async def insert_one(self, item):
            self.items.append(item)

    path = tmp_path / filename
    path.write_bytes(content)
    oid = ObjectId()
    documents = FakeDocuments(path, oid)
    history = FakeHistory()
    monkeypatch.setattr(worker_service, "documents", documents)
    monkeypatch.setattr(worker_service, "processing_history", history)

    await worker_service.process_document(str(oid))

    assert documents.updates[-1]["status"] == "failed"
    assert documents.updates[-1]["failure"]
    assert history.items[-1]["event"] == "processing_failed"
    assert history.items[-1]["error"]
