from decimal import Decimal

from app.schemas.invoice import Invoice


TWOPLACES = Decimal("0.01")


def money(value: Decimal | None) -> Decimal | None:
    if value is None:
        return None
    return value.quantize(TWOPLACES)


def add_related_review_errors(validation: dict, comparisons: list[dict]) -> None:
    for comparison in comparisons:
        for mismatch in comparison["mismatches"]:
            validation["errors"].append({
                "code": "cross_document_mismatch",
                "field": mismatch["field"],
                "message": (
                    f"{mismatch['field'].replace('_', ' ').capitalize()} differs across "
                    f"related documents: {mismatch['current_value'] if mismatch['current_value'] is not None else 'missing'} "
                    f"vs {mismatch['compared_value'] if mismatch['compared_value'] is not None else 'missing'}. "
                    "Verify both source documents."
                ),
                "expected": mismatch["compared_value"],
                "actual": mismatch["current_value"],
            })
        if comparison.get("duplicate"):
            validation["errors"].append({
                "code": "duplicate_invoice",
                "field": "invoice_number",
                "message": (
                    f"Duplicate invoice detected in {comparison.get('filename') or 'a related document'}. "
                    "Confirm whether this is a duplicate upload."
                ),
            })
    if validation["errors"]:
        validation["valid"] = False
        validation["requires_manual_review"] = True


def validate_invoice(invoice: Invoice) -> dict:
    errors = []
    missing = []

    required = [
        ("invoice_number", invoice.invoice_number),
        ("invoice_date", invoice.invoice_date),
        ("supplier_name", invoice.supplier_name),
        ("customer_name", invoice.customer_name),
        ("subtotal", invoice.subtotal),
        ("tax", invoice.tax),
        ("tax_rate", invoice.tax_rate),
        ("total", invoice.total),
        ("currency", invoice.currency),
    ]
    for field, value in required:
        if value is None or (isinstance(value, str) and not value.strip()):
            missing.append(field)
            errors.append({
                "code": "missing_field",
                "field": field,
                "message": f"{field.replace('_', ' ').capitalize()} is missing. Verify it against the original document.",
            })

    for field in ("subtotal", "tax", "total"):
        value = getattr(invoice, field)
        must_be_positive = field in {"subtotal", "total"}
        if value is not None and (
            not value.is_finite()
            or value < 0
            or (must_be_positive and value == 0)
        ):
            errors.append({
                "code": "invalid_numeric_value",
                "field": field,
                "message": (
                    f"{field.replace('_', ' ').capitalize()} must be a valid "
                    f"{'positive' if must_be_positive else 'non-negative'} number; "
                    f"review the extracted value {value}."
                ),
                "expected": (
                    "a finite number greater than 0"
                    if must_be_positive
                    else "a finite number greater than or equal to 0"
                ),
                "actual": str(value),
            })

    if invoice.tax_rate is not None and (
        not invoice.tax_rate.is_finite() or invoice.tax_rate < 0
    ):
        errors.append({
            "code": "invalid_numeric_value",
            "field": "tax_rate",
            "message": f"Tax rate must be a valid non-negative percentage; review the extracted rate {invoice.tax_rate}.",
            "expected": "a finite rate greater than or equal to 0",
            "actual": str(invoice.tax_rate),
        })

    line_total = Decimal("0")
    all_line_amounts_present = bool(invoice.line_items)
    if not invoice.line_items:
        errors.append({
            "code": "missing_line_items",
            "field": "line_items",
            "message": "No line items were identified. Check the original document for itemized products or services.",
        })
    for index, item in enumerate(invoice.line_items):
        line_number = index + 1
        prefix = f"line_items[{line_number}]"
        values = {
            "description": item.description,
            "quantity": item.quantity,
            "unit_price": item.unit_price,
            "amount": item.amount,
        }
        for field, value in values.items():
            if value is None or (isinstance(value, str) and not value.strip()):
                errors.append({
                    "code": "missing_line_value",
                    "field": f"{prefix}.{field}",
                    "message": (
                        f"Line item {index + 1} {field.replace('_', ' ')} is missing. "
                        "Verify this value in the original document."
                    ),
                })
                if field == "amount":
                    all_line_amounts_present = False
            elif field in {"unit_price", "amount"} and (
                not value.is_finite() or value <= 0
            ):
                errors.append({
                    "code": "invalid_numeric_value",
                    "field": f"{prefix}.{field}",
                    "message": (
                        f"Line item {line_number} {field.replace('_', ' ')} must be "
                        f"a valid positive number; review the extracted value {value}."
                    ),
                    "expected": "a finite number greater than 0",
                    "actual": str(value),
                })
                if field == "amount":
                    all_line_amounts_present = False

        quantity = item.quantity
        if quantity is not None and (
            not quantity.is_finite()
            or quantity < 0
        ):
            errors.append({
                "code": "invalid_quantity",
                "field": f"{prefix}.quantity",
                "message": (
                    f"Line item {line_number} quantity must be a finite non-negative "
                    f"number; extracted value is {quantity}."
                ),
                "expected": "a finite number greater than or equal to 0",
                "actual": str(quantity),
            })

        if item.quantity is not None and item.unit_price is not None and item.amount is not None:
            if all(value.is_finite() for value in (item.quantity, item.unit_price, item.amount)):
                expected_amount = money(item.quantity * item.unit_price)
                if money(item.amount) != expected_amount:
                    errors.append({
                        "code": "line_amount_mismatch",
                        "field": f"{prefix}.amount",
                        "message": (
                            f"Line item {index + 1} amount does not equal quantity × "
                            f"unit price: expected {expected_amount}, extracted {money(item.amount)}."
                        ),
                        "expected": str(expected_amount),
                        "actual": str(money(item.amount)),
                    })
        if item.amount is not None and item.amount.is_finite() and item.amount >= 0:
            line_total += item.amount

    if (
        invoice.subtotal is not None
        and all_line_amounts_present
        and invoice.subtotal.is_finite()
        and money(invoice.subtotal) != money(line_total)
    ):
        errors.append({
            "code": "subtotal_mismatch",
            "field": "subtotal",
            "message": (
                f"Subtotal does not match the sum of line-item amounts: expected "
                f"{money(line_total)}, extracted {money(invoice.subtotal)}."
            ),
            "expected": str(money(line_total)),
            "actual": str(money(invoice.subtotal)),
        })

    if (
        invoice.subtotal is not None
        and invoice.tax is not None
        and invoice.total is not None
        and all(value.is_finite() for value in (invoice.subtotal, invoice.tax, invoice.total))
    ):
        calculated_total = money(invoice.subtotal + invoice.tax)
        if calculated_total != money(invoice.total):
            errors.append({"code": "total_mismatch", "field": "total",
                           "message": f"Total does not equal subtotal + tax: expected {calculated_total}, extracted {money(invoice.total)}.",
                           "expected": str(calculated_total), "actual": str(money(invoice.total))})

    if (
        invoice.subtotal is not None
        and invoice.tax is not None
        and invoice.subtotal.is_finite()
        and invoice.tax.is_finite()
        and invoice.subtotal > 0
    ):
        calculated_rate = (invoice.tax / invoice.subtotal).quantize(Decimal("0.0001"))
        if invoice.tax_rate is not None and abs(calculated_rate - invoice.tax_rate) > Decimal("0.001"):
            errors.append({
                "code": "tax_rate_mismatch",
                "field": "tax_rate",
                "message": (
                    f"Tax amount implies a rate of {calculated_rate * 100}%, but the "
                    f"extracted tax rate is {invoice.tax_rate * 100}%. Verify the rate "
                    "and tax amount against the original."
                ),
                "expected": str(calculated_rate),
                "actual": str(invoice.tax_rate),
            })

    for field in invoice.uncertain_fields:
        errors.append({
            "code": "uncertain_extraction",
            "field": field,
            "message": (
                f"{field.replace('_', ' ').capitalize()} could not be read confidently. "
                "Verify it against the original document."
            ),
        })

    return {
        "valid": not errors,
        "missing_fields": missing,
        "errors": errors,
        "requires_manual_review": bool(errors),
    }
