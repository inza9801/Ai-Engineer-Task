from decimal import Decimal
from datetime import date

from app.schemas.invoice import Invoice, LineItem
from app.services.validation_service import validate_invoice


def test_dynamic_line_and_total_validation():
    invoice = Invoice(
        invoice_number="INV-TEST-001",
        invoice_date=date(2026, 1, 1),
        supplier_name="Test Supplier",
        customer_name="Test Customer",
        currency="BDT",
        subtotal=Decimal("300"),
        tax=Decimal("30"),
        tax_rate=Decimal("0.1"),
        total=Decimal("330"),
        line_items=[
            LineItem(description="A", quantity=Decimal("2"), unit_price=Decimal("100"), amount=Decimal("200")),
            LineItem(description="B", quantity=Decimal("1"), unit_price=Decimal("100"), amount=Decimal("100")),
        ],
    )
    result = validate_invoice(invoice)
    assert result["valid"] is True


def test_mismatched_total_requires_review():
    invoice = Invoice(subtotal=Decimal("100"), tax=Decimal("10"), total=Decimal("111"))
    result = validate_invoice(invoice)
    assert result["requires_manual_review"] is True
    assert any(error["code"] == "total_mismatch" for error in result["errors"])


def test_missing_invoice_and_line_item_values_are_reported_for_review():
    invoice = Invoice(line_items=[LineItem()])

    result = validate_invoice(invoice)
    error_fields = {error["field"] for error in result["errors"]}

    assert set(result["missing_fields"]) == {
        "invoice_number",
        "invoice_date",
        "supplier_name",
        "customer_name",
        "subtotal",
        "tax",
        "tax_rate",
        "total",
        "currency",
    }
    assert {
        "line_items[1].description",
        "line_items[1].quantity",
        "line_items[1].unit_price",
        "line_items[1].amount",
    } <= error_fields
    assert result["requires_manual_review"] is True


def test_negative_quantity_and_nonpositive_prices_require_review():
    invoice = Invoice(
        subtotal=Decimal("10"),
        tax=Decimal("0"),
        total=Decimal("10"),
        line_items=[
            LineItem(
                description="Invalid item",
                quantity=Decimal("-0.5"),
                unit_price=Decimal("-1"),
                amount=Decimal("0"),
            )
        ],
    )

    errors = validate_invoice(invoice)["errors"]

    assert {
        "line_items[1].quantity",
        "line_items[1].unit_price",
        "line_items[1].amount",
    } <= {error["field"] for error in errors}
    assert any(error["code"] == "invalid_quantity" for error in errors)
    assert all("Line item 1" in error["message"] for error in errors if error["field"].startswith("line_items"))


def test_fractional_nonnegative_quantity_is_valid():
    invoice = Invoice(
        invoice_number="INV-FRACTION",
        invoice_date=date(2026, 1, 1),
        supplier_name="Supplier",
        customer_name="Customer",
        currency="USD",
        subtotal=Decimal("50"),
        tax=Decimal("0"),
        tax_rate=Decimal("0"),
        total=Decimal("50"),
        line_items=[
            LineItem(
                description="Bulk material",
                quantity=Decimal("0.5"),
                unit_price=Decimal("100"),
                amount=Decimal("50"),
            )
        ],
    )

    assert validate_invoice(invoice)["valid"] is True


def test_zero_quantity_is_not_rejected_by_quantity_validation():
    result = validate_invoice(Invoice(
        line_items=[
            LineItem(
                description="No charge item",
                quantity=Decimal("0"),
                unit_price=Decimal("10"),
                amount=Decimal("1"),
            )
        ],
    ))

    assert not any(error["code"] == "invalid_quantity" for error in result["errors"])


def test_zero_subtotal_and_total_are_not_accepted_as_positive_invoice_amounts():
    errors = validate_invoice(Invoice(
        subtotal=Decimal("0"),
        tax=Decimal("0"),
        total=Decimal("0"),
    ))["errors"]

    assert {"subtotal", "total"} <= {
        error["field"]
        for error in errors
        if error["code"] == "invalid_numeric_value"
    }


def test_empty_line_items_are_reported_without_calculating_missing_values():
    result = validate_invoice(Invoice())

    assert any(
        error["code"] == "missing_line_items"
        and "Check the original document" in error["message"]
        for error in result["errors"]
    )
