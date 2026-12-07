from datetime import date
from decimal import Decimal
import re
from types import SimpleNamespace

import pandas as pd
import pytest
from bson import ObjectId

from app.schemas.invoice import Invoice, LineItem
from app.services import extraction_service, worker_service
from app.services.invoice_matching import (
    compare_invoice_fields,
    same_invoice_identity,
    same_invoice_record,
)
from app.services.validation_service import validate_invoice


@pytest.mark.asyncio
async def test_spreadsheet_rows_are_sent_to_ai_for_semantic_mapping(tmp_path, monkeypatch):
    csv_path = tmp_path / "invoice.csv"
    pd.DataFrame([{
        "Bill Ref": "INV-001",
        "Vendor": "ABC Ltd",
        "Net Amount": "1000",
        "VAT": "150",
        "Gross": "1150",
    }]).to_csv(csv_path, index=False)
    seen_text = []

    async def fake_ollama_extract(text):
        seen_text.append(text)
        return {
            "invoices": [{
                "invoice_number": "INV-001",
                "invoice_date": None,
                "supplier_name": "ABC Ltd",
                "customer_name": None,
                "subtotal": 1000,
                "tax": 150,
                "tax_rate": 0.15,
                "total": 1150,
                "currency": None,
                "line_items": [],
                "uncertain_fields": [],
            }]
        }

    monkeypatch.setattr(extraction_service, "ollama_extract", fake_ollama_extract)

    invoices, source_type = await extraction_service.extract_invoice(csv_path)

    assert source_type == "spreadsheet"
    assert "Bill Ref" in seen_text[0] and "Net Amount" in seen_text[0]
    assert invoices[0].invoice_number == "INV-001"
    assert invoices[0].supplier_name == "ABC Ltd"
    assert invoices[0].subtotal == Decimal("1000")
    assert invoices[0].tax == Decimal("150")
    assert invoices[0].tax_rate == Decimal("0.15")
    assert invoices[0].total == Decimal("1150")


@pytest.mark.asyncio
async def test_hundred_pdf_pages_are_extracted_as_hundred_invoices(tmp_path, monkeypatch):
    seen_pages = []

    def fake_read_pdf_pages(_path):
        return [f"PDF Invoice {number}" for number in range(1, 101)]

    async def fake_ollama_extract(text, *, single_invoice=False):
        seen_pages.append((text, single_invoice))
        return {"invoices": [{"invoice_number": text.removeprefix("PDF Invoice ")}]}

    monkeypatch.setattr(extraction_service, "read_pdf_pages", fake_read_pdf_pages)
    monkeypatch.setattr(extraction_service, "ollama_extract", fake_ollama_extract)

    invoices, source_type = await extraction_service.extract_invoice(tmp_path / "large.pdf")

    assert source_type == "pdf"
    assert len(seen_pages) == len(invoices) == 100
    assert all(single_invoice for _, single_invoice in seen_pages)
    assert [invoice.invoice_number for invoice in invoices] == [
        str(number) for number in range(1, 101)
    ]


@pytest.mark.asyncio
async def test_each_excel_worksheet_is_extracted_as_one_invoice(tmp_path, monkeypatch):
    workbook_path = tmp_path / "multiple-invoices.xlsx"
    with pd.ExcelWriter(workbook_path, engine="openpyxl") as writer:
        for number in range(1, 101):
            pd.DataFrame([
                ["Invoice Number", f"INV-{number:03}"],
                ["Total", number * 10],
            ]).to_excel(
                writer,
                sheet_name=f"Invoice {number}",
                header=False,
                index=False,
            )

    calls = []

    async def fake_ollama_extract(text, *, single_invoice=False):
        calls.append((text, single_invoice))
        invoice_number = re.search(r"INV-\d{3}", text).group()
        return {"invoices": [{"invoice_number": invoice_number}]}

    monkeypatch.setattr(extraction_service, "ollama_extract", fake_ollama_extract)

    invoices, source_type = await extraction_service.extract_invoice(workbook_path)

    assert source_type == "spreadsheet"
    assert len(calls) == len(invoices) == 100
    assert all(single_invoice for _, single_invoice in calls)
    assert [invoice.invoice_number for invoice in invoices] == [
        f"INV-{number:03}" for number in range(1, 101)
    ]


@pytest.mark.asyncio
async def test_pdf_page_must_return_exactly_one_invoice(tmp_path, monkeypatch):
    monkeypatch.setattr(
        extraction_service,
        "read_pdf_pages",
        lambda _path: ["First invoice", "Second invoice"],
    )

    async def fake_ollama_extract(_text, *, single_invoice=False):
        return {"invoices": []}

    monkeypatch.setattr(extraction_service, "ollama_extract", fake_ollama_extract)

    with pytest.raises(ValueError, match="PDF page 1: expected exactly one invoice"):
        await extraction_service.extract_invoice(tmp_path / "multiple.pdf")


@pytest.mark.asyncio
async def test_oversized_pdf_page_fails_with_page_number(tmp_path, monkeypatch):
    monkeypatch.setattr(
        extraction_service,
        "read_pdf_pages",
        lambda _path: ["x" * 30001],
    )

    with pytest.raises(ValueError, match="PDF page 1: Invoice text exceeds"):
        await extraction_service.extract_invoice(tmp_path / "oversized.pdf")


def test_normalization_keeps_missing_values_null_and_marks_uncertainty():
    invoice = extraction_service.normalize_invoice({
        "invoice_number": None,
        "invoice_date": "not a date",
        "supplier_name": None,
        "customer_name": None,
        "subtotal": "not numeric",
        "tax": None,
        "tax_rate": None,
        "total": None,
        "currency": None,
        "line_items": [],
        "uncertain_fields": ["supplier_name"],
    })

    assert invoice.invoice_number is None
    assert invoice.invoice_date is None
    assert invoice.subtotal is None
    assert {"invoice_date", "subtotal", "supplier_name"} <= set(invoice.uncertain_fields)


def test_extraction_uncertainty_uses_one_based_line_numbers():
    invoice = extraction_service.normalize_invoice({
        "line_items": [{
            "description": "Widget",
            "quantity": "not a number",
            "unit_price": 5,
            "amount": 5,
        }],
    })

    assert "line_items[1].quantity" in invoice.uncertain_fields


def test_worker_deduplicates_repeated_invoice_extractions_and_keeps_best_record():
    shared = {
        "invoice_number": "INV-001",
        "supplier_name": "Supplier",
        "customer_name": "Customer",
        "subtotal": Decimal("100"),
        "tax": Decimal("7.5"),
        "total": Decimal("107.5"),
        "currency": "USD",
        "line_items": [
            LineItem(description="Mouse", quantity=Decimal("1"), unit_price=Decimal("100"), amount=Decimal("100"))
        ],
    }
    incorrect_rate = Invoice(**shared, tax_rate=Decimal("7.5"))
    correct_rate = Invoice(**shared, tax_rate=Decimal("0.075"))

    deduplicated = worker_service.deduplicate_extracted_invoices([
        incorrect_rate,
        correct_rate,
        incorrect_rate,
    ])

    assert len(deduplicated) == 1
    assert deduplicated[0].tax_rate == Decimal("0.075")


def test_tax_calculations_support_fractional_nonnegative_quantities():
    invoice = Invoice(
        invoice_number="INV-75",
        invoice_date=date(2026, 1, 1),
        supplier_name="Supplier",
        customer_name="Customer",
        subtotal=Decimal("200"),
        tax=Decimal("15"),
        tax_rate=Decimal("0.075"),
        total=Decimal("215"),
        currency="USD",
        line_items=[
            LineItem(
                description="Item",
                quantity=Decimal("2"),
                unit_price=Decimal("100"),
                amount=Decimal("200"),
            )
        ],
    )
    assert validate_invoice(invoice)["valid"] is True

    invoice.line_items[0].quantity = Decimal("1.5")
    invoice.line_items[0].amount = Decimal("150")
    invoice.subtotal = Decimal("150")
    invoice.tax = Decimal("15")
    invoice.tax_rate = Decimal("0.1")
    invoice.total = Decimal("165")
    assert validate_invoice(invoice)["valid"] is True

    invoice.line_items[0].quantity = Decimal("-0.5")
    result = validate_invoice(invoice)
    assert result["requires_manual_review"] is True
    assert any(error["code"] == "invalid_quantity" for error in result["errors"])


def test_invoice_matching_detects_duplicate_identity_and_financial_mismatches():
    pdf_invoice = {
        "invoice_number": "INV-001",
        "supplier_name": "ABC Ltd",
        "customer_name": "Customer",
        "subtotal": 1000,
        "tax": 150,
        "total": 1150,
        "currency": "USD",
    }
    workbook_invoice = {
        "invoice_number": " inv-001 ",
        "supplier_name": "abc ltd",
        "customer_name": "Customer",
        "subtotal": 1000,
        "tax": 250,
        "total": 1250,
        "currency": "USD",
    }

    assert same_invoice_identity(pdf_invoice, workbook_invoice)
    assert not same_invoice_record(pdf_invoice, workbook_invoice)
    assert {item["field"] for item in compare_invoice_fields(pdf_invoice, workbook_invoice)} == {"tax", "total"}

    same_invoice = {**pdf_invoice, "subtotal": 1000.001, "tax": 150.001, "total": 1150.001}
    assert same_invoice_record(pdf_invoice, same_invoice)


@pytest.mark.asyncio
async def test_worker_persists_cross_document_mismatches_and_review_status(tmp_path, monkeypatch):
    current_document_id = ObjectId()
    previous_document_id = ObjectId()
    previous_invoice_id = ObjectId()
    current_invoice = Invoice(
        invoice_number="INV-001",
        supplier_name="ABC Ltd",
        customer_name="Customer",
        subtotal=Decimal("1000"),
        tax=Decimal("250"),
        tax_rate=Decimal("0.25"),
        total=Decimal("1250"),
        currency="USD",
        line_items=[
            LineItem(
                description="Laptop",
                quantity=Decimal("2"),
                unit_price=Decimal("500"),
                amount=Decimal("1000"),
            )
        ],
    )
    existing_invoice = {
        "_id": previous_invoice_id,
        "document_id": previous_document_id,
        "source_filename": "invoice.pdf",
        "extracted": {
            "invoice_number": "INV-001",
            "supplier_name": "ABC Ltd",
            "customer_name": "Customer",
            "subtotal": 1000,
            "tax": 150,
            "total": 1150,
            "currency": "USD",
        },
        "validation": {"valid": True, "requires_manual_review": False, "errors": []},
    }

    class FakeDocuments:
        def __init__(self):
            self.items = {
                current_document_id: {
                    "_id": current_document_id,
                    "storage_path": str(tmp_path / "register.xlsx"),
                    "filename": "register.xlsx",
                },
                previous_document_id: {"_id": previous_document_id, "status": "completed"},
            }

        async def find_one(self, query):
            return self.items.get(query["_id"])

        async def update_one(self, query, update):
            self.items[query["_id"]].update(update["$set"])

    class FakeInvoices:
        def __init__(self):
            self.items = [existing_invoice]

        def find(self, query):
            matches = [
                item for item in self.items
                if item["document_id"] != query["document_id"]["$ne"]
                and re.match(
                    query["extracted.invoice_number"]["$regex"],
                    item["extracted"].get("invoice_number", ""),
                    re.IGNORECASE,
                )
            ]
            return SimpleNamespace(to_list=lambda length: _resolved(matches[:length]))

        async def insert_one(self, item):
            item["_id"] = ObjectId()
            self.items.append(item)
            return SimpleNamespace(inserted_id=item["_id"])

        async def update_one(self, query, update):
            record = next(item for item in self.items if item["_id"] == query["_id"])
            record.update(update["$set"])

    async def _resolved(value):
        return value

    class FakeCollection:
        async def insert_one(self, item):
            return SimpleNamespace(inserted_id=ObjectId())

    documents = FakeDocuments()
    invoices = FakeInvoices()
    monkeypatch.setattr(worker_service, "documents", documents)
    monkeypatch.setattr(worker_service, "invoices", invoices)
    monkeypatch.setattr(worker_service, "processing_history", FakeCollection())

    async def fake_extract(path):
        return [current_invoice], "spreadsheet"

    async def fake_enrichment(extracted):
        return {
            "supplier_industries": [],
            "customer_industries": [],
            "product_categories": ["office equipment"],
            "search_terms": ["mouse"],
            "line_item_hints": [{
                "line_number": 1,
                "description": "Laptop",
                "product_type": "laptop computer",
                "search_terms": ["portable computer"],
            }],
        }

    async def fake_index(*args, **kwargs):
        return None

    monkeypatch.setattr(worker_service, "extract_invoice", fake_extract)
    monkeypatch.setattr(worker_service, "generate_search_enrichment", fake_enrichment)
    monkeypatch.setattr(worker_service, "index_invoice", fake_index)

    await worker_service.process_document(str(current_document_id))

    new_invoice = invoices.items[-1]
    mismatch_fields = {
        error["field"] for error in new_invoice["validation"]["errors"]
        if error["code"] == "cross_document_mismatch"
    }
    assert mismatch_fields == {"tax", "total"}
    assert new_invoice["cross_document_comparisons"][0]["filename"] == "invoice.pdf"
    assert new_invoice["search_enrichment"]["line_item_hints"][0]["description"] == "Laptop"
    assert documents.items[current_document_id]["status"] == "completed"
    assert documents.items[current_document_id]["validation_status"] == "requires_review"
    assert documents.items[previous_document_id]["validation_status"] == "requires_review"


@pytest.mark.asyncio
async def test_worker_marks_cross_format_duplicate_and_reopens_prior_approval(tmp_path, monkeypatch):
    current_document_id = ObjectId()
    previous_document_id = ObjectId()
    previous_invoice_id = ObjectId()
    invoice = Invoice(
        invoice_number="INV-SAME-PDF",
        invoice_date=date(2026, 1, 1),
        supplier_name="Northwind",
        customer_name="Fabrikam",
        subtotal=Decimal("100"),
        tax=Decimal("10"),
        tax_rate=Decimal("0.1"),
        total=Decimal("110"),
        currency="USD",
        line_items=[
            LineItem(
                description="Widget",
                quantity=Decimal("1"),
                unit_price=Decimal("100"),
                amount=Decimal("100"),
            )
        ],
    )
    extracted = worker_service.bson_safe(invoice.model_dump())
    existing_invoice = {
        "_id": previous_invoice_id,
        "document_id": previous_document_id,
        "source_filename": "first-copy.xlsx",
        "extracted": extracted,
        "validation": validate_invoice(invoice),
        "review_status": "approved",
        "cross_document_comparisons": [],
    }

    class FakeDocuments:
        def __init__(self):
            self.items = {
                current_document_id: {
                    "_id": current_document_id,
                    "storage_path": str(tmp_path / "second-copy.pdf"),
                    "filename": "second-copy.pdf",
                },
                previous_document_id: {
                    "_id": previous_document_id,
                    "status": "completed",
                    "validation_status": "approved",
                },
            }

        async def find_one(self, query):
            return self.items.get(query["_id"])

        async def update_one(self, query, update):
            self.items[query["_id"]].update(update["$set"])

    class FakeInvoices:
        def __init__(self):
            self.items = [existing_invoice]

        def find(self, query):
            matches = [
                record for record in self.items
                if record["document_id"] != query["document_id"]["$ne"]
                and re.match(
                    query["extracted.invoice_number"]["$regex"],
                    record["extracted"].get("invoice_number", ""),
                    re.IGNORECASE,
                )
            ]
            return SimpleNamespace(to_list=lambda length: _resolved(matches[:length]))

        async def insert_one(self, record):
            record["_id"] = ObjectId()
            self.items.append(record)
            return SimpleNamespace(inserted_id=record["_id"])

        async def update_one(self, query, update):
            record = next(item for item in self.items if item["_id"] == query["_id"])
            record.update(update["$set"])

    async def _resolved(value):
        return value

    class FakeHistory:
        async def insert_one(self, record):
            return None

    async def fake_extract(path):
        return [invoice], "pdf"

    async def fake_enrichment(value):
        return {}

    async def fake_index(*args, **kwargs):
        return None

    documents = FakeDocuments()
    invoices = FakeInvoices()
    monkeypatch.setattr(worker_service, "documents", documents)
    monkeypatch.setattr(worker_service, "invoices", invoices)
    monkeypatch.setattr(worker_service, "processing_history", FakeHistory())
    monkeypatch.setattr(worker_service, "extract_invoice", fake_extract)
    monkeypatch.setattr(worker_service, "generate_search_enrichment", fake_enrichment)
    monkeypatch.setattr(worker_service, "index_invoice", fake_index)

    await worker_service.process_document(str(current_document_id))

    new_invoice = invoices.items[-1]
    assert new_invoice["cross_document_comparisons"][0]["duplicate"] is True
    new_duplicate_error = next(
        error for error in new_invoice["validation"]["errors"]
        if error["code"] == "duplicate_invoice"
    )
    assert "first-copy.xlsx" in new_duplicate_error["message"]
    assert existing_invoice["cross_document_comparisons"][0]["duplicate"] is True
    old_duplicate_error = next(
        error for error in existing_invoice["validation"]["errors"]
        if error["code"] == "duplicate_invoice"
    )
    assert "second-copy.pdf" in old_duplicate_error["message"]
    assert "first-copy.xlsx" not in old_duplicate_error["message"]
    assert existing_invoice["review_status"] == "requires_review"
    assert documents.items[current_document_id]["validation_status"] == "requires_review"
    assert documents.items[previous_document_id]["validation_status"] == "requires_review"


@pytest.mark.asyncio
async def test_worker_aggregates_review_status_across_multipage_invoices(tmp_path, monkeypatch):
    def make_invoice(number, total="110"):
        return Invoice(
            invoice_number=number,
            invoice_date=date(2026, 1, 1),
            supplier_name="Northwind",
            customer_name="Fabrikam",
            subtotal=Decimal("100"),
            tax=Decimal("10"),
            tax_rate=Decimal("0.1"),
            total=Decimal(total),
            currency="USD",
            line_items=[
                LineItem(
                    description="Widget",
                    quantity=Decimal("1"),
                    unit_price=Decimal("100"),
                    amount=Decimal("100"),
                )
            ],
        )

    scenarios = {
        "clean-pages.pdf": (
            [make_invoice("INV-CLEAN-1"), make_invoice("INV-CLEAN-2")],
            "pending_review",
        ),
        "mixed-pages.pdf": (
            [make_invoice("INV-MIXED-1"), make_invoice("INV-MIXED-2", total="115")],
            "requires_review",
        ),
    }

    class FakeDocuments:
        def __init__(self):
            self.items = {}
            for filename in scenarios:
                document_id = ObjectId()
                self.items[document_id] = {
                    "_id": document_id,
                    "storage_path": str(tmp_path / filename),
                    "filename": filename,
                }

        async def find_one(self, query):
            return self.items.get(query["_id"])

        async def update_one(self, query, update):
            self.items[query["_id"]].update(update["$set"])

    class FakeInvoices:
        def __init__(self):
            self.items = []

        def find(self, query):
            return SimpleNamespace(to_list=lambda length: _resolved([]))

        async def insert_one(self, record):
            record["_id"] = ObjectId()
            self.items.append(record)
            return SimpleNamespace(inserted_id=record["_id"])

        async def update_one(self, query, update):
            record = next(item for item in self.items if item["_id"] == query["_id"])
            record.update(update["$set"])

    async def _resolved(value):
        return value

    class FakeHistory:
        async def insert_one(self, record):
            return None

    documents = FakeDocuments()
    invoices = FakeInvoices()

    async def fake_extract(path):
        extracted, _ = scenarios[path.name]
        return extracted, "pdf"

    async def fake_enrichment(value):
        return {}

    async def fake_index(*args, **kwargs):
        return None

    monkeypatch.setattr(worker_service, "documents", documents)
    monkeypatch.setattr(worker_service, "invoices", invoices)
    monkeypatch.setattr(worker_service, "processing_history", FakeHistory())
    monkeypatch.setattr(worker_service, "extract_invoice", fake_extract)
    monkeypatch.setattr(worker_service, "generate_search_enrichment", fake_enrichment)
    monkeypatch.setattr(worker_service, "index_invoice", fake_index)

    for document_id, document in documents.items.items():
        await worker_service.process_document(str(document_id))
        invoice_records = [
            record for record in invoices.items
            if record["document_id"] == document_id
        ]
        expected_status = scenarios[document["filename"]][1]
        assert len(invoice_records) == 2
        assert document["validation_status"] == expected_status
        invoice_statuses = [record["review_status"] for record in invoice_records]
        if expected_status == "pending_review":
            assert invoice_statuses == ["pending_review", "pending_review"]
        else:
            assert invoice_statuses == ["pending_review", "requires_review"]
