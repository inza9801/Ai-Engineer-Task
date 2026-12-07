from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException

from app.routers import documents as documents_router


class FakeCursor:
    def __init__(self, records):
        self.records = records

    async def to_list(self, length=None):
        return self.records if length is None else self.records[:length]

    def __aiter__(self):
        async def iterate():
            for record in self.records:
                yield record

        return iterate()


@pytest.mark.asyncio
async def test_delete_removes_document_and_clears_duplicate_review_from_survivor(
    tmp_path,
    monkeypatch,
):
    document_id = ObjectId()
    related_document_id = ObjectId()
    invoice_id = ObjectId()
    related_invoice_id = ObjectId()
    original_path = tmp_path / "duplicate.pdf"
    original_path.write_bytes(b"synthetic pdf")
    document = {
        "_id": document_id,
        "filename": "duplicate.pdf",
        "status": "queued",
        "storage_path": str(original_path),
    }
    related_document = {
        "_id": related_document_id,
        "status": "completed",
        "validation_status": "requires_review",
    }
    extracted = {
        "invoice_number": "INV-001",
        "invoice_date": date(2026, 1, 1),
        "supplier_name": "Northwind",
        "customer_name": "Fabrikam",
        "subtotal": Decimal("100"),
        "tax": Decimal("10"),
        "tax_rate": Decimal("0.1"),
        "total": Decimal("110"),
        "currency": "USD",
        "line_items": [{
            "description": "Widget",
            "quantity": Decimal("1"),
            "unit_price": Decimal("100"),
            "amount": Decimal("100"),
        }],
        "uncertain_fields": [],
    }
    target_invoice = {
        "_id": invoice_id,
        "document_id": document_id,
        "extracted": extracted,
        "cross_document_comparisons": [],
    }
    related_invoice = {
        "_id": related_invoice_id,
        "document_id": related_document_id,
        "extracted": extracted,
        "review_status": "requires_review",
        "validation": {"requires_manual_review": True, "errors": [{"code": "duplicate_invoice"}]},
        "cross_document_comparisons": [{
            "document_id": str(document_id),
            "filename": "duplicate.pdf",
            "invoice_id": str(invoice_id),
            "mismatches": [],
            "duplicate": True,
        }],
    }

    class FakeDocuments:
        def __init__(self):
            self.items = {document_id: document, related_document_id: related_document}

        async def find_one(self, query):
            return self.items.get(query["_id"])

        async def update_one(self, query, update):
            record = self.items.get(query["_id"])
            if not record or (record.get("status") == "processing" and "status" in query):
                return SimpleNamespace(modified_count=0)
            record.update(update["$set"])
            return SimpleNamespace(modified_count=1)

        async def delete_one(self, query):
            self.items.pop(query["_id"], None)

    class FakeInvoices:
        def __init__(self):
            self.items = [target_invoice, related_invoice]

        def find(self, query):
            if "cross_document_comparisons.invoice_id" in query:
                target_ids = query["cross_document_comparisons.invoice_id"]["$in"]
                matches = [
                    record for record in self.items
                    if any(
                        comparison.get("invoice_id") in target_ids
                        for comparison in record.get("cross_document_comparisons", [])
                    )
                ]
            else:
                matches = [
                    record for record in self.items
                    if record["document_id"] == query["document_id"]
                ]
            return FakeCursor(matches)

        async def update_one(self, query, update):
            record = next(item for item in self.items if item["_id"] == query["_id"])
            record.update(update["$set"])

        async def delete_many(self, query):
            self.items = [
                record for record in self.items
                if record["document_id"] != query["document_id"]
            ]

    class FakeHistory:
        async def delete_many(self, query):
            return None

    removed_from_index = []

    async def remove_index(invoice_id):
        removed_from_index.append(invoice_id)

    documents = FakeDocuments()
    invoices = FakeInvoices()
    monkeypatch.setattr(documents_router, "documents", documents)
    monkeypatch.setattr(documents_router, "invoices", invoices)
    monkeypatch.setattr(documents_router, "processing_history", FakeHistory())
    monkeypatch.setattr(documents_router, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(documents_router, "remove_invoice_from_index", remove_index)

    result = await documents_router.delete_document(str(document_id))

    assert result == {"id": str(document_id), "deleted": True}
    assert document_id not in documents.items
    assert not original_path.exists()
    assert removed_from_index == [str(invoice_id)]
    assert related_invoice["cross_document_comparisons"] == []
    assert related_invoice["validation"]["errors"] == []
    assert related_invoice["review_status"] == "pending_review"
    assert related_document["validation_status"] == "pending_review"


@pytest.mark.asyncio
async def test_delete_refuses_documents_currently_processing(tmp_path, monkeypatch):
    document_id = ObjectId()
    document = {
        "_id": document_id,
        "status": "processing",
        "storage_path": str(tmp_path / "busy.pdf"),
    }

    class FakeDocuments:
        async def find_one(self, query):
            return document

    monkeypatch.setattr(documents_router, "documents", FakeDocuments())

    with pytest.raises(HTTPException) as error:
        await documents_router.delete_document(str(document_id))

    assert error.value.status_code == 409
