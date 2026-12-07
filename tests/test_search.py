import re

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
    document = {
        "_id": document_id,
        "filename": "mouse-invoice.pdf",
        "size_bytes": 2048,
        "created_at": "2026-05-01T10:30:00+00:00",
        "status": "completed",
    }

    class Cursor:
        def __init__(self, items):
            self.items = items

        def sort(self, *args):
            return self

        def limit(self, *args):
            return self

        async def to_list(self, length):
            return self.items

    class FakeInvoices:
        query = None

        def find(self, query):
            self.query = query
            return Cursor(records)

    class FakeDocuments:
        query = None

        def find(self, query, projection):
            self.query = query
            return Cursor([document])

    fake_invoices = FakeInvoices()
    fake_documents = FakeDocuments()
    monkeypatch.setattr(search_router, "invoices", fake_invoices)
    monkeypatch.setattr(search_router, "documents", fake_documents)

    result = await search_router.search(q="mouse", invoice_date="2026-05-01")

    assert result["results"][0]["source_filename"] == "mouse-invoice.pdf"
    assert result["results"][0]["filename"] == "mouse-invoice.pdf"
    assert result["results"][0]["size_bytes"] == 2048
    assert result["results"][0]["document_created_at"] == document["created_at"]
    assert result["results"][0]["document_status"] == "completed"
    assert fake_documents.query["_id"]["$in"] == [document_id]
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
    assert {
        "source_filename": {"$regex": "mouse", "$options": "i"}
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


@pytest.mark.asyncio
async def test_keyword_search_matches_file_names_with_or_without_extension(monkeypatch):
    class Cursor:
        def sort(self, *args):
            return self

        def limit(self, *args):
            return self

        async def to_list(self, length):
            return []

    class FakeInvoices:
        def find(self, query):
            self.query = query
            return Cursor()

    fake_invoices = FakeInvoices()
    monkeypatch.setattr(search_router, "invoices", fake_invoices)

    for query in ("annual-report", "annual-report.pdf"):
        await search_router.search(q=query)
        filename_filter = {
            "source_filename": {"$regex": re.escape(query), "$options": "i"}
        }
        assert filename_filter in fake_invoices.query["$or"]
        assert re.search(
            filename_filter["source_filename"]["$regex"],
            "annual-report.pdf",
            re.IGNORECASE,
        )


@pytest.mark.asyncio
async def test_semantic_results_include_source_file_metadata(monkeypatch):
    document_id = ObjectId()
    invoice_id = ObjectId()
    document = {
        "_id": document_id,
        "filename": "semantic-result.pdf",
        "size_bytes": 4096,
        "created_at": "2026-05-02T10:30:00+00:00",
        "status": "completed",
    }

    async def fake_semantic_search(query, limit):
        return [{
            "_id": str(invoice_id),
            "document_id": str(document_id),
            "source_filename": "semantic-result.pdf",
            "extracted": {},
        }]

    class Cursor:
        async def to_list(self, length):
            return [document]

    class FakeDocuments:
        def find(self, query, projection):
            return Cursor()

    monkeypatch.setattr(search_router, "semantic_search", fake_semantic_search)
    monkeypatch.setattr(search_router, "documents", FakeDocuments())

    result = await search_router.search(q="widget", semantic=True)

    assert result["mode"] == "semantic"
    assert result["results"][0]["size_bytes"] == 4096
    assert result["results"][0]["document_created_at"] == document["created_at"]
