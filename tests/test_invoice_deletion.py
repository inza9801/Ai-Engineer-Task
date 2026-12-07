from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException

from app.routers import documents as documents_router
from app.routers import validation as validation_router
from app.schemas.invoice import Invoice, LineItem


class FakeCursor:
    def __init__(self, records):
        self.records = records

    async def to_list(self, length=None):
        return self.records if length is None else self.records[:length]


@pytest.mark.asyncio
async def test_last_invoice_delete_hides_document_but_preserves_original_file(tmp_path, monkeypatch):
    document_id = ObjectId()
    related_document_id = ObjectId()
    invoice_id = ObjectId()
    other_invoice_id = ObjectId()
    related_invoice_id = ObjectId()
    original_path = tmp_path / "source.pdf"
    original_path.write_bytes(b"original document")
    extracted = Invoice(
        invoice_number="INV-001",
        invoice_date=date(2026, 1, 1),
        supplier_name="Northwind",
        customer_name="Fabrikam",
        subtotal=Decimal("100"),
        tax=Decimal("10"),
        tax_rate=Decimal("0.1"),
        total=Decimal("110"),
        currency="USD",
        line_items=[
            LineItem(description="Widget", quantity=1, unit_price=100, amount=100)
        ],
    ).model_dump(mode="python")
    invoice = {
        "_id": invoice_id,
        "document_id": document_id,
        "extracted": extracted,
        "cross_document_comparisons": [],
    }
    other_invoice = {
        "_id": other_invoice_id,
        "document_id": document_id,
        "extracted": extracted,
        "review_status": "pending_review",
        "validation": {"requires_manual_review": False},
        "cross_document_comparisons": [],
    }
    related_invoice = {
        "_id": related_invoice_id,
        "document_id": related_document_id,
        "extracted": extracted,
        "review_status": "requires_review",
        "validation": {"requires_manual_review": True},
        "cross_document_comparisons": [{
            "invoice_id": str(invoice_id),
            "document_id": str(document_id),
            "filename": "source.pdf",
            "mismatches": [],
            "duplicate": True,
        }],
    }
    document = {
        "_id": document_id,
        "storage_path": str(original_path),
        "status": "completed",
        "invoice_ids": [invoice_id, other_invoice_id],
        "validation_status": "requires_review",
    }
    related_document = {
        "_id": related_document_id,
        "status": "completed",
        "invoice_ids": [related_invoice_id],
        "validation_status": "requires_review",
    }

    class FakeInvoices:
        def __init__(self):
            self.items = [invoice, other_invoice, related_invoice]

        async def find_one(self, query):
            return next((item for item in self.items if item["_id"] == query["_id"]), None)

        def find(self, query):
            if "cross_document_comparisons.invoice_id" in query:
                target_id = query["cross_document_comparisons.invoice_id"]
                records = [
                    item
                    for item in self.items
                    if any(
                        comparison.get("invoice_id") == target_id
                        for comparison in item.get("cross_document_comparisons", [])
                    )
                ]
            else:
                records = [
                    item for item in self.items
                    if item["document_id"] == query["document_id"]
                ]
            return FakeCursor(records)

        async def update_one(self, query, update):
            record = next(item for item in self.items if item["_id"] == query["_id"])
            record.update(update["$set"])

        async def delete_one(self, query):
            self.items = [item for item in self.items if item["_id"] != query["_id"]]
            return SimpleNamespace(deleted_count=1)

    class FakeDocuments:
        def __init__(self):
            self.items = {document_id: document, related_document_id: related_document}

        async def find_one(self, query):
            return self.items.get(query["_id"])

        async def update_one(self, query, update):
            record = self.items[query["_id"]]
            if "$pull" in update:
                field, value = next(iter(update["$pull"].items()))
                record[field] = [item for item in record.get(field, []) if item != value]
            record.update(update.get("$set", {}))

    removed_from_index = []

    async def remove_index(target_id):
        removed_from_index.append(target_id)

    invoices = FakeInvoices()
    documents = FakeDocuments()
    monkeypatch.setattr(validation_router, "invoices", invoices)
    monkeypatch.setattr(validation_router, "documents", documents)
    monkeypatch.setattr(validation_router, "remove_invoice_from_index", remove_index)

    result = await validation_router.delete_invoice(str(invoice_id))

    assert result["deleted"] is True
    assert result["document_empty"] is False
    assert result["document_id"] == str(document_id)
    assert [item["_id"] for item in invoices.items] == [other_invoice_id, related_invoice_id]
    assert documents.items[document_id] is document
    assert document["invoice_ids"] == [other_invoice_id]
    assert original_path.is_file()
    assert removed_from_index == [str(invoice_id)]
    assert related_invoice["cross_document_comparisons"] == []
    assert related_invoice["review_status"] == "pending_review"
    assert related_document["validation_status"] == "pending_review"
    assert document["validation_status"] == "pending_review"

    result = await validation_router.delete_invoice(str(other_invoice_id))

    assert result["document_empty"] is True
    assert invoices.items == [related_invoice]
    assert document["invoice_ids"] == []
    assert document["hidden_from_workspace"] is True
    assert original_path.is_file()
    assert removed_from_index == [str(invoice_id), str(other_invoice_id)]


@pytest.mark.asyncio
async def test_delete_invoice_refuses_while_source_document_is_processing(monkeypatch):
    invoice_id = ObjectId()
    document_id = ObjectId()
    invoice = {"_id": invoice_id, "document_id": document_id}
    document = {"_id": document_id, "status": "processing"}
    removed_from_index = []

    class FakeInvoices:
        async def find_one(self, query):
            return invoice

    class FakeDocuments:
        async def find_one(self, query):
            return document

    async def remove_index(target_id):
        removed_from_index.append(target_id)

    monkeypatch.setattr(validation_router, "invoices", FakeInvoices())
    monkeypatch.setattr(validation_router, "documents", FakeDocuments())
    monkeypatch.setattr(validation_router, "remove_invoice_from_index", remove_index)

    with pytest.raises(HTTPException) as error:
        await validation_router.delete_invoice(str(invoice_id))

    assert error.value.status_code == 409
    assert removed_from_index == []


@pytest.mark.asyncio
async def test_document_list_omits_documents_hidden_after_last_invoice_delete(monkeypatch):
    visible = {"_id": ObjectId(), "filename": "visible.pdf", "invoice_ids": []}
    hidden = {
        "_id": ObjectId(),
        "filename": "empty.pdf",
        "invoice_ids": [],
        "hidden_from_workspace": True,
    }

    class Cursor:
        def __init__(self, items):
            self.items = items

        def sort(self, *args):
            return self

        def limit(self, *args):
            return self

        def __aiter__(self):
            async def iterate():
                for item in self.items:
                    yield item

            return iterate()

    class FakeDocuments:
        def find(self, query):
            assert query["hidden_from_workspace"] == {"$ne": True}
            return Cursor([visible])

    monkeypatch.setattr(documents_router, "documents", FakeDocuments())

    result = await documents_router.list_documents()

    assert [item["filename"] for item in result] == ["visible.pdf"]


@pytest.mark.asyncio
async def test_reprocessing_unhides_a_hidden_source_document(monkeypatch):
    document_id = ObjectId()
    document = {
        "_id": document_id,
        "status": "completed",
        "hidden_from_workspace": True,
    }

    class FakeDocuments:
        async def find_one(self, query):
            return document

        async def update_one(self, query, update):
            document.update(update["$set"])

    monkeypatch.setattr(documents_router, "documents", FakeDocuments())

    result = await documents_router.reprocess(str(document_id))

    assert result == {"id": str(document_id), "status": "queued"}
    assert document["hidden_from_workspace"] is False
