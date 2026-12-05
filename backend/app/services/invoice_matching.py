import re
from decimal import Decimal, InvalidOperation


COMPARISON_FIELDS = (
    "invoice_number",
    "supplier_name",
    "customer_name",
    "subtotal",
    "tax",
    "total",
    "currency",
)


def normalized_text(value) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip().casefold()


def normalized_money(value) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError, TypeError):
        return None


def same_invoice_identity(left: dict, right: dict) -> bool:
    left_data = left.get("extracted", left)
    right_data = right.get("extracted", right)
    left_number = normalized_text(left_data.get("invoice_number"))
    if not left_number or left_number != normalized_text(right_data.get("invoice_number")):
        return False
    for field in ("supplier_name", "customer_name"):
        left_value = normalized_text(left_data.get(field))
        right_value = normalized_text(right_data.get(field))
        if left_value and right_value and left_value != right_value:
            return False
    return True


def same_invoice_record(left: dict, right: dict) -> bool:
    left_data = left.get("extracted", left)
    right_data = right.get("extracted", right)
    if not same_invoice_identity(left_data, right_data):
        return False
    for field in ("supplier_name", "customer_name"):
        if not normalized_text(left_data.get(field)) or not normalized_text(right_data.get(field)):
            return False
    left_total = normalized_money(left_data.get("total"))
    right_total = normalized_money(right_data.get("total"))
    return left_total is not None and left_total == right_total


def compare_invoice_fields(left: dict, right: dict) -> list[dict]:
    left_data = left.get("extracted", left)
    right_data = right.get("extracted", right)
    mismatches = []
    for field in COMPARISON_FIELDS:
        left_value = left_data.get(field)
        right_value = right_data.get(field)
        if field in {"subtotal", "tax", "total"}:
            matches = normalized_money(left_value) == normalized_money(right_value)
        else:
            matches = normalized_text(left_value) == normalized_text(right_value)
        if not matches:
            mismatches.append({
                "field": field,
                "current_value": left_value,
                "compared_value": right_value,
            })
    return mismatches
