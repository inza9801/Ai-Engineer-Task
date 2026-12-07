from types import SimpleNamespace
import fitz
from datetime import date
from decimal import Decimal

import pandas as pd
import pytest
from bson import ObjectId
from fastapi import BackgroundTasks, HTTPException
from PIL import Image

from app.routers import documents as documents_router
from app.routers import validation as validation_router
from app.schemas.invoice import Invoice, LineItem


@pytest.mark.asyncio
async def test_original_file_preview_shows_spreadsheet_contents(tmp_path, monkeypatch):
    document_id = ObjectId()
    workbook_path = tmp_path / "source.xlsx"
    pd.DataFrame([["Invoice Number", "INV-001"], ["Gross", 1150]]).to_excel(
        workbook_path, header=False, index=False
    )

    class FakeDocuments:
        async def find_one(self, query):
            return {
                "_id": document_id,
                "filename": "source.xlsx",
                "storage_path": str(workbook_path),
            }

    monkeypatch.setattr(documents_router, "documents", FakeDocuments())
    monkeypatch.setattr(documents_router, "UPLOAD_DIR", tmp_path)

    response = await documents_router.preview_original_file(str(document_id))
    body = response.body.decode("utf-8")

    assert response.status_code == 200
    assert "Invoice Number" in body
    assert "INV-001" in body
    assert f"/api/documents/{document_id}/file" in body


@pytest.mark.asyncio
async def test_original_file_preview_rejects_storage_paths_outside_upload_root(tmp_path, monkeypatch):
    document_id = ObjectId()
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    outside_path = tmp_path / "outside.pdf"
    outside_path.write_bytes(b"not a real PDF")

    class FakeDocuments:
        async def find_one(self, query):
            return {
                "_id": document_id,
                "filename": "outside.pdf",
                "storage_path": str(outside_path),
            }

    monkeypatch.setattr(documents_router, "documents", FakeDocuments())
    monkeypatch.setattr(documents_router, "UPLOAD_DIR", upload_dir)

    with pytest.raises(HTTPException) as error:
        await documents_router.preview_original_file(str(document_id))
    assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_pdf_preview_uses_custom_paginated_image_view(tmp_path, monkeypatch):
    document_id = ObjectId()
    pdf_path = tmp_path / "invoice.pdf"
    pdf = fitz.open()
    pdf.new_page().insert_text((72, 72), "First page")
    pdf.new_page().insert_text((72, 72), "Second page")
    pdf.save(pdf_path)
    pdf.close()

    class FakeDocuments:
        async def find_one(self, query):
            return {
                "_id": document_id,
                "filename": "invoice.pdf",
                "storage_path": str(pdf_path),
            }

    monkeypatch.setattr(documents_router, "documents", FakeDocuments())
    monkeypatch.setattr(documents_router, "UPLOAD_DIR", tmp_path)

    response = await documents_router.preview_original_file(str(document_id), page=2)
    page_response = await documents_router.preview_page(str(document_id), 2)

    assert response.status_code == 200
    assert "Page 2 of 2" in response.body.decode("utf-8")
    assert "preview/pages/2" in response.body.decode("utf-8")
    assert "<iframe" not in response.body.decode("utf-8")
    assert page_response.media_type == "image/png"
    assert page_response.headers["X-Preview-Page-Count"] == "2"
    assert page_response.body.startswith(b"\x89PNG")


@pytest.mark.asyncio
async def test_multipage_tiff_preview_renders_the_requested_frame(tmp_path, monkeypatch):
    document_id = ObjectId()
    tiff_path = tmp_path / "scan.tiff"
    Image.new("RGB", (20, 20), "white").save(
        tiff_path,
        save_all=True,
        append_images=[Image.new("RGB", (20, 20), "black")],
    )

    class FakeDocuments:
        async def find_one(self, query):
            return {
                "_id": document_id,
                "filename": "scan.tiff",
                "storage_path": str(tiff_path),
            }

    monkeypatch.setattr(documents_router, "documents", FakeDocuments())
    monkeypatch.setattr(documents_router, "UPLOAD_DIR", tmp_path)

    response = await documents_router.preview_original_file(str(document_id), page=2)
    page_response = await documents_router.preview_page(str(document_id), 2)

    assert "Page 2 of 2" in response.body.decode("utf-8")
    assert page_response.headers["X-Preview-Page-Count"] == "2"
    assert page_response.body.startswith(b"\x89PNG")


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix", [".jpg", ".png"])
async def test_single_page_images_use_the_same_custom_preview(tmp_path, monkeypatch, suffix):
    document_id = ObjectId()
    image_path = tmp_path / f"scan{suffix}"
    Image.new("RGB", (20, 20), "white").save(image_path)

    class FakeDocuments:
        async def find_one(self, query):
            return {
                "_id": document_id,
                "filename": image_path.name,
                "storage_path": str(image_path),
            }

    monkeypatch.setattr(documents_router, "documents", FakeDocuments())
    monkeypatch.setattr(documents_router, "UPLOAD_DIR", tmp_path)

    response = await documents_router.preview_original_file(str(document_id))
    page_response = await documents_router.preview_page(str(document_id), 1)

    assert "Page 1 of 1" in response.body.decode("utf-8")
    assert page_response.media_type == "image/png"
    assert page_response.body.startswith(b"\x89PNG")


@pytest.mark.asyncio
async def test_corrupted_pdf_preview_returns_a_reviewable_error(tmp_path, monkeypatch):
    document_id = ObjectId()
    pdf_path = tmp_path / "corrupted.pdf"
    pdf_path.write_bytes(b"not a PDF")

    class FakeDocuments:
        async def find_one(self, query):
            return {
                "_id": document_id,
                "filename": "corrupted.pdf",
                "storage_path": str(pdf_path),
            }

    monkeypatch.setattr(documents_router, "documents", FakeDocuments())
    monkeypatch.setattr(documents_router, "UPLOAD_DIR", tmp_path)

    response = await documents_router.preview_original_file(str(document_id))

    assert response.status_code == 422
    assert "Preview unavailable" in response.body.decode("utf-8")
    assert f"/api/documents/{document_id}/file" in response.body.decode("utf-8")


@pytest.mark.asyncio
async def test_invoice_requires_clean_validation_before_approval(monkeypatch):
    invoice_id = ObjectId()
    document_id = ObjectId()
    invoice_record = {
        "_id": invoice_id,
        "document_id": document_id,
        "validation": {"requires_manual_review": True, "errors": [{"field": "total"}]},
    }

    class FakeInvoices:
        async def find_one(self, query):
            return invoice_record

        async def update_one(self, query, update):
            invoice_record.update(update["$set"])

        def find(self, query):
            async def to_list(length):
                return [invoice_record]

            return SimpleNamespace(to_list=to_list)

    class FakeDocuments:
        def __init__(self):
            self.status = None

        async def update_one(self, query, update):
            self.status = update["$set"]["validation_status"]

    documents = FakeDocuments()
    monkeypatch.setattr(validation_router, "invoices", FakeInvoices())
    monkeypatch.setattr(validation_router, "documents", documents)

    with pytest.raises(HTTPException) as error:
        await validation_router.approve_invoice(str(invoice_id))
    assert error.value.status_code == 409

    invoice_record["validation"] = {"requires_manual_review": False, "errors": []}
    response = await validation_router.approve_invoice(str(invoice_id))

    assert response["review_status"] == "approved"
    assert response["document_validation_status"] == "approved"
    assert documents.status == "approved"


@pytest.mark.asyncio
async def test_manual_correction_refreshes_semantic_index(monkeypatch):
    invoice_id = ObjectId()
    document_id = ObjectId()
    record = {
        "_id": invoice_id,
        "document_id": document_id,
        "source_filename": "invoice.pdf",
        "cross_document_comparisons": [],
        "extracted": {},
    }

    class FakeCursor:
        async def to_list(self, length):
            return [record]

    class FakeInvoices:
        async def find_one(self, query):
            return record

        async def update_one(self, query, update):
            record.update(update["$set"])

        def find(self, query):
            return FakeCursor()

    class FakeDocuments:
        async def update_one(self, query, update):
            return None

    indexed = []
    enrichment_calls = []

    async def fake_enrichment(extracted):
        enrichment_calls.append(extracted)
        return {
            "supplier_industries": ["technology"],
            "customer_industries": [],
            "product_categories": ["computer peripherals"],
            "search_terms": ["wireless mouse"],
        }

    async def fake_index(*args):
        indexed.append(args)

    monkeypatch.setattr(validation_router, "invoices", FakeInvoices())
    monkeypatch.setattr(validation_router, "documents", FakeDocuments())
    monkeypatch.setattr(validation_router, "generate_search_enrichment", fake_enrichment)
    monkeypatch.setattr(validation_router, "index_invoice", fake_index)

    payload = Invoice(
        invoice_number="INV-100",
        invoice_date=date(2026, 1, 1),
        supplier_name="Northstar Systems",
        customer_name="Green Valley Farms",
        subtotal=Decimal("100"),
        tax=Decimal("10"),
        tax_rate=Decimal("0.1"),
        total=Decimal("110"),
        currency="USD",
        line_items=[
            LineItem(description="Wireless mouse", quantity=1, unit_price=100, amount=100)
        ],
    )
    background_tasks = BackgroundTasks()
    result = await validation_router.correct_invoice(str(invoice_id), payload, background_tasks)

    assert result["review_status"] == "pending_review"
    assert result["semantic_index_status"] == "pending"
    assert indexed == []
    assert enrichment_calls == []
    assert record["semantic_index_status"] == "pending"
    await background_tasks()
    assert enrichment_calls == [payload.model_dump(mode="json")]
    assert indexed[0][0:2] == (str(invoice_id), str(document_id))
    assert indexed[0][2]["line_items"][0]["description"] == "Wireless mouse"
    assert record["search_enrichment"]["product_categories"] == ["computer peripherals"]
    assert record["semantic_index_status"] == "indexed"


@pytest.mark.asyncio
async def test_manual_semantic_index_failure_is_saved_for_review(monkeypatch):
    invoice_id = ObjectId()
    record = {"_id": invoice_id}
    removed = []

    class FakeInvoices:
        async def find_one(self, query):
            return record

        async def update_one(self, query, update):
            record.update(update["$set"])

    async def fake_enrichment(extracted):
        return {}

    async def fake_index(*args):
        raise validation_router.SemanticIndexError("embedding service unavailable")

    async def fake_remove(identifier):
        removed.append(identifier)

    monkeypatch.setattr(validation_router, "invoices", FakeInvoices())
    monkeypatch.setattr(validation_router, "generate_search_enrichment", fake_enrichment)
    monkeypatch.setattr(validation_router, "index_invoice", fake_index)
    monkeypatch.setattr(validation_router, "remove_invoice_from_index", fake_remove)

    await validation_router.refresh_corrected_invoice_index(
        str(invoice_id),
        str(ObjectId()),
        {"line_items": []},
        "invoice.pdf",
    )

    assert record["semantic_index_status"] == "failed"
    assert "embedding service unavailable" in record["semantic_index_error"]
    assert removed == [str(invoice_id)]


@pytest.mark.asyncio
async def test_background_index_does_not_restore_invoice_deleted_during_indexing(monkeypatch):
    invoice_id = ObjectId()
    record = {"_id": invoice_id}
    indexed = []
    removed = []

    class FakeInvoices:
        async def find_one(self, query):
            return record if record else None

        async def update_one(self, query, update):
            if record:
                record.update(update["$set"])

    async def fake_enrichment(extracted):
        return {}

    async def fake_index(*args):
        indexed.append(args[0])
        record.clear()

    async def fake_remove(identifier):
        removed.append(identifier)

    monkeypatch.setattr(validation_router, "invoices", FakeInvoices())
    monkeypatch.setattr(validation_router, "generate_search_enrichment", fake_enrichment)
    monkeypatch.setattr(validation_router, "index_invoice", fake_index)
    monkeypatch.setattr(validation_router, "remove_invoice_from_index", fake_remove)

    await validation_router.refresh_corrected_invoice_index(
        str(invoice_id),
        str(ObjectId()),
        {"line_items": []},
        "invoice.pdf",
    )

    assert indexed == [str(invoice_id)]
    assert removed == [str(invoice_id)]

