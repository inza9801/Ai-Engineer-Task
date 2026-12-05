from bson import ObjectId
import pytest

from app.routers import search as search_router


@pytest.mark.asyncio
async def test_keyword_search_includes_invoice_date_and_line_item_descriptions(monkeypatch):
    document_id = ObjectId()
    invoice_id = ObjectId()
    records = [{
        "_id": invoice_id,
        "document_id": document_id,
        "source_filename": "mouse-invoice.pdf",
        "extracted": {
            "invoice_number": "INV-001",
            "invoice_date": "2026-05-01",
            "supplier_name": "Northstar",
            "customer_name": "Orchid",
            "line_items": [{"description": "Wireless mouse"}],
        },
    }]

    class Cursor:
        def sort(self, *args):
            return self

        def limit(self, *args):
            return self

        async def to_list(self, length):
            return records

    class FakeInvoices:
        query = None

        def find(self, query):
            self.query = query
            return Cursor()

    fake_invoices = FakeInvoices()
    monkeypatch.setattr(search_router, "invoices", fake_invoices)

    result = await search_router.search(q="mouse", invoice_date="2026-05-01")

    assert result["results"][0]["source_filename"] == "mouse-invoice.pdf"
    assert fake_invoices.query["extracted.invoice_date"] == {
        "$regex": "2026\\-05\\-01",
        "$options": "i",
    }
    assert {
        "extracted.line_items.description": {
            "$regex": "mouse",
            "$options": "i",
        }
    } in fake_invoices.query["$or"]
    assert {
        "extracted.invoice_number": {"$regex": "mouse", "$options": "i"}
    } in fake_invoices.query["$or"]


@pytest.mark.asyncio
async def test_keyword_search_escapes_invoice_number_patterns(monkeypatch):
    class Cursor:
        def sort(self, *args):
            return self

        def limit(self, *args):
            return self

        async def to_list(self, length):
            return []

    class FakeInvoices:
        query = None

        def find(self, query):
            self.query = query
            return Cursor()

    fake_invoices = FakeInvoices()
    monkeypatch.setattr(search_router, "invoices", fake_invoices)

    await search_router.search(invoice_number="INV[1]")

    assert fake_invoices.query["extracted.invoice_number"] == {
        "$regex": "INV\\[1\\]",
        "$options": "i",
    }
