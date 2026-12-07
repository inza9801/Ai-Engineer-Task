import json

import chromadb
from bson import ObjectId
import pytest
from chromadb.config import Settings

from app.services.search import enrichment, indexing, query, text


def test_search_context_contains_company_industry_and_product_concepts():
    context = text.build_search_document(
        {
            "supplier_name": "Northstar Systems",
            "customer_name": "Green Valley Farms",
            "line_items": [{"description": "Wireless mouse"}],
        },
        "invoice.pdf",
        {
            "supplier_industries": ["technology"],
            "customer_industries": ["agriculture"],
            "product_categories": ["computer peripherals"],
            "search_terms": ["computer mouse", "pointing device"],
            "line_item_hints": [{
                "line_number": 1,
                "product_type": "computer mouse",
                "search_terms": ["pointing device"],
            }],
        },
    )

    assert "Supplier industry search hints: technology" in context
    assert "Customer industry search hints: agriculture" in context
    assert "Product categories: computer peripherals" in context
    assert "Related search terms: computer mouse, pointing device" in context
    assert "Wireless mouse" in context
    assert "Line item 1: Wireless mouse" in context
    assert "product type computer mouse; related terms: pointing device" in context
    assert (
        "This invoice contains a product: Wireless mouse, computer mouse, pointing device."
        in context
    )
    assert "This invoice has products related to:" in context


def test_search_enrichment_discards_invalid_and_duplicate_terms():
    normalized = enrichment.normalize_search_enrichment({
        "supplier_industries": ["Technology", " technology ", 1],
        "customer_industries": None,
        "product_categories": ["computer peripherals"],
        "search_terms": ["mouse"],
    })

    assert normalized == {
        "supplier_industries": ["Technology"],
        "customer_industries": [],
        "product_categories": ["computer peripherals"],
        "search_terms": ["mouse"],
        "line_item_hints": [],
    }


@pytest.mark.asyncio
async def test_ai_search_enrichment_uses_company_names_and_line_descriptions(monkeypatch):
    seen_requests = []
    model_result = {
        "supplier_industries": ["technology"],
        "customer_industries": ["agriculture"],
        "product_categories": ["computer peripherals"],
        "search_terms": ["computer mouse", "pointing device"],
        "line_item_hints": [{
            "line_number": 1,
            "product_type": "computer mouse",
            "search_terms": ["pointing device"],
        }],
    }

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"message": {"content": json.dumps(model_result)}}

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, json):
            seen_requests.append(json)
            return FakeResponse()

    monkeypatch.setattr(enrichment.httpx, "AsyncClient", lambda timeout: FakeClient())

    result = await enrichment.generate_search_enrichment({
        "supplier_name": "Northstar Systems",
        "customer_name": "Green Valley Farms",
        "line_items": [
            {"description": "Wireless mouse"},
            {"description": "Laser printer"},
        ],
    })

    assert result["supplier_industries"] == ["technology"]
    assert result["customer_industries"] == ["agriculture"]
    assert result["line_item_hints"] == [
        {
            "line_number": 1,
            "description": "Wireless mouse",
            "product_type": "computer mouse",
            "search_terms": ["pointing device"],
        },
        {
            "line_number": 2,
            "description": "Laser printer",
            "product_type": "Laser printer",
            "search_terms": [],
        },
    ]
    assert "Northstar Systems" in seen_requests[0]["messages"][0]["content"]
    assert "Wireless mouse" in seen_requests[0]["messages"][0]["content"]


@pytest.mark.asyncio
async def test_semantic_results_follow_chromadb_rank_order(monkeypatch):
    first_id = ObjectId()
    second_id = ObjectId()
    records = [
        {
            "_id": first_id,
            "document_id": ObjectId(),
            "source_filename": "first.pdf",
            "extracted": {"line_items": [{"description": "Wireless mouse"}]},
        },
        {
            "_id": second_id,
            "document_id": ObjectId(),
            "source_filename": "second.xlsx",
            "extracted": {"line_items": [{"description": "Gaming mouse"}]},
        },
    ]

    class Cursor:
        async def to_list(self, length):
            return records

    class FakeInvoices:
        def find(self, query):
            assert query["_id"]["$in"] == [first_id, second_id]
            return Cursor()

    async def no_backfill():
        return None

    async def fake_embed(query):
        assert query == "all mouse purchases"
        return [0.1, 0.2]

    async def fake_concepts(query):
        return {key: (["mouse"] if key == "product_terms" else []) for key in (
            "supplier_industries", "customer_industries", "product_categories",
            "product_terms", "supplier_names", "customer_names", "invoice_terms",
            "search_terms",
        )}

    monkeypatch.setattr(indexing, "ensure_indexed", no_backfill)
    monkeypatch.setattr(indexing, "embed", fake_embed)
    monkeypatch.setattr(query, "expand_search_query", fake_concepts)
    monkeypatch.setattr(
        indexing,
        "_query",
        lambda vector, limit: [(str(first_id), 0.94), (str(second_id), 0.71)],
    )
    monkeypatch.setattr(query, "invoices", FakeInvoices())

    results = await query.semantic_search("all mouse purchases", 10)

    assert [record["source_filename"] for record in results] == ["first.pdf", "second.xlsx"]
    assert results[0]["semantic_score"] == 0.94
    assert results[0]["document_id"] == str(records[0]["document_id"])


@pytest.mark.asyncio
async def test_query_concepts_filter_semantic_candidates_to_direct_evidence(monkeypatch):
    seen_requests = []
    records = [
        {
            "_id": "invoice-tech",
            "extracted": {
                "supplier_name": "Northstar Systems",
                "customer_name": "Green Valley Farms",
                "line_items": [{"description": "Wireless mouse"}],
            },
            "search_enrichment": {
                "supplier_industries": ["technology"],
                "customer_industries": ["agriculture"],
                "product_categories": ["computer peripherals"],
                "search_terms": ["computer mouse"],
                "line_item_hints": [{
                    "line_number": 1,
                    "description": "Wireless mouse",
                    "product_type": "computer mouse",
                    "search_terms": ["pointing device"],
                }],
            },
        },
        {
            "_id": "invoice-paper",
            "extracted": {
                "supplier_name": "Paper Co",
                "customer_name": "Office",
                "line_items": [{"description": "A4 paper"}],
            },
            "search_enrichment": {"search_terms": ["computer mouse"]},
        },
    ]

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"message": {"content": json.dumps({
                "supplier_industries": [],
                "customer_industries": [],
                "product_categories": ["technology"],
                "product_terms": ["computer mouse", "pointing device"],
                "supplier_names": [],
                "customer_names": [],
                "invoice_terms": [],
                "search_terms": [],
            })}}

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, json):
            seen_requests.append(json)
            return FakeResponse()

    monkeypatch.setattr(query.httpx, "AsyncClient", lambda timeout: FakeClient())

    concepts = await query.expand_search_query("tech company and mouse")
    result = query.filter_relevant_invoices(records, concepts)

    assert [record["_id"] for record in result] == ["invoice-tech"]
    agriculture_query = query.normalize_query_concepts(
        {"customer_industries": ["agriculture/farming"]},
        "agriculture buyer",
    )
    mouse_query = query.normalize_query_concepts(
        {"product_terms": ["computer mouse", "pointing device"]},
        "mouse",
    )
    unrelated_query = query.normalize_query_concepts(
        {"search_terms": ["spacecraft cooking"]},
        "spacecraft cooking",
    )
    assert [record["_id"] for record in query.filter_relevant_invoices(records, agriculture_query)] == [
        "invoice-tech"
    ]
    assert [record["_id"] for record in query.filter_relevant_invoices(records, mouse_query)] == [
        "invoice-tech"
    ]
    assert query.filter_relevant_invoices(records, unrelated_query) == []
    query_prompt = seen_requests[0]["messages"][1]["content"]
    assert "tech company and mouse" in query_prompt


def test_semantic_search_does_not_match_product_concepts_to_company_names():
    record = {
        "_id": "invoice-paper",
        "extracted": {
            "supplier_name": "Technology Office Supply",
            "customer_name": "Green Valley Farms",
            "invoice_number": "INV-204",
            "invoice_date": "2026-04-02",
            "currency": "USD",
            "line_items": [{"description": "A4 paper ream"}],
        },
        "search_enrichment": {
            "supplier_industries": [],
            "customer_industries": [],
            "product_categories": ["paper products"],
            "search_terms": ["copy paper"],
        },
    }

    for concepts in (
        {"product_categories": ["technology"]},
        {"search_terms": ["technology"]},
    ):
        normalized = query.normalize_query_concepts(
            concepts,
            "technology",
        )
        assert query.filter_relevant_invoices([record], normalized) == []


@pytest.mark.asyncio
async def test_invoice_indexing_and_query_use_persistent_chromadb_collection(tmp_path, monkeypatch):
    collection = chromadb.PersistentClient(
        path=str(tmp_path / "chroma"),
        settings=Settings(anonymized_telemetry=False),
    ).get_or_create_collection(
        "test_invoice_search",
        metadata={"hnsw:space": "cosine"},
    )
    mouse_id = ObjectId()
    laptop_id = ObjectId()
    records = [
        {
            "_id": mouse_id,
            "document_id": ObjectId(),
            "source_filename": "mouse.pdf",
            "extracted": {"line_items": [{"description": "Wireless mouse"}]},
        },
        {
            "_id": laptop_id,
            "document_id": ObjectId(),
            "source_filename": "laptop.pdf",
            "extracted": {"line_items": [{"description": "Laptop"}]},
        },
    ]

    class Cursor:
        async def to_list(self, length):
            return records

    class FakeInvoices:
        def find(self, query):
            return Cursor()

    async def fake_embed(text):
        return [1.0, 0.0] if "mouse" in text.casefold() else [0.0, 1.0]

    async def no_backfill():
        return None

    async def mouse_concepts(query):
        return {
            "supplier_industries": [],
            "customer_industries": [],
            "product_categories": [],
            "product_terms": ["mouse"],
            "supplier_names": [],
            "customer_names": [],
            "invoice_terms": [],
            "search_terms": [],
        }

    monkeypatch.setattr(indexing, "_collection", collection)
    monkeypatch.setattr(indexing, "embed", fake_embed)
    monkeypatch.setattr(indexing, "ensure_indexed", no_backfill)
    monkeypatch.setattr(query, "expand_search_query", mouse_concepts)
    fake_invoices = FakeInvoices()
    monkeypatch.setattr(indexing, "invoices", fake_invoices)
    monkeypatch.setattr(query, "invoices", fake_invoices)

    await indexing.index_invoice(
        str(mouse_id),
        str(records[0]["document_id"]),
        {"line_items": [{"description": "Wireless mouse"}]},
        "mouse.pdf",
        {},
    )
    await indexing.index_invoice(
        str(laptop_id),
        str(records[1]["document_id"]),
        {"line_items": [{"description": "Laptop"}]},
        "laptop.pdf",
        {},
    )
    results = await query.semantic_search("mouse", 2)

    assert results[0]["source_filename"] == "mouse.pdf"
    assert results[0]["semantic_score"] == pytest.approx(1.0)
    assert len(results) == 1
    indexed_metadata = collection.get(ids=[str(mouse_id)], include=["metadatas"])["metadatas"][0]
    assert indexed_metadata["search_text_version"] == indexing.SEARCH_TEXT_VERSION


@pytest.mark.asyncio
async def test_ensure_indexed_rebuilds_older_search_text_versions(monkeypatch):
    invoice_id = ObjectId()
    document_id = ObjectId()
    record = {
        "_id": invoice_id,
        "document_id": document_id,
        "source_filename": "inventory.xlsx",
        "extracted": {
            "supplier_name": "Office Supply Co.",
            "customer_name": "Example Buyer",
            "line_items": [{"description": "Wireless mouse"}],
        },
        "search_enrichment": {
            "line_item_hints": [{
                "line_number": 1,
                "product_type": "computer mouse",
                "search_terms": ["pointing device"],
            }],
        },
    }

    class Cursor:
        def __aiter__(self):
            self.returned = False
            return self

        async def __anext__(self):
            if self.returned:
                raise StopAsyncIteration
            self.returned = True
            return record

    class FakeInvoices:
        def find(self, query):
            return Cursor()

    indexed = []

    async def fake_index_invoice(*args):
        indexed.append(args)

    monkeypatch.setattr(indexing, "_indexed_invoice_versions", lambda: {
        str(invoice_id): indexing.SEARCH_TEXT_VERSION - 1,
    })
    monkeypatch.setattr(indexing, "invoices", FakeInvoices())
    monkeypatch.setattr(indexing, "index_invoice", fake_index_invoice)

    await indexing.ensure_indexed()

    assert len(indexed) == 1
    assert indexed[0][:2] == (str(invoice_id), str(document_id))
