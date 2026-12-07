from datetime import date, datetime
from decimal import Decimal

from .enrichment import normalize_search_enrichment


def bson_safe(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: bson_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [bson_safe(item) for item in value]
    return value


def build_search_document(
    extracted: dict,
    source_filename: str | None,
    enrichment: dict | None = None,
) -> str:
    enrichment = normalize_search_enrichment(
        enrichment or {},
        extracted.get("line_items") or [],
        (extracted.get("supplier_name") or "", extracted.get("customer_name") or ""),
    )

    def value_or_blank(value):
        return "" if value is None else value

    lines = [
        "Invoice search context",
        "Invoice product inventory:",
        f"Source file: {source_filename or ''}",
        f"Invoice number: {value_or_blank(extracted.get('invoice_number'))}",
        f"Invoice date: {value_or_blank(extracted.get('invoice_date'))}",
        f"Supplier: {value_or_blank(extracted.get('supplier_name'))}",
        f"Customer or buyer: {value_or_blank(extracted.get('customer_name'))}",
        f"Subtotal: {value_or_blank(extracted.get('subtotal'))}",
        f"Tax: {value_or_blank(extracted.get('tax'))}",
        f"Total: {value_or_blank(extracted.get('total'))}",
        f"Currency: {value_or_blank(extracted.get('currency'))}",
        f"Supplier industry search hints: {', '.join(enrichment['supplier_industries'])}",
        f"Customer industry search hints: {', '.join(enrichment['customer_industries'])}",
        f"Product categories: {', '.join(enrichment['product_categories'])}",
        f"Related search terms: {', '.join(enrichment['search_terms'])}",
        "Line items:",
    ]
    hints_by_number = {
        hint["line_number"]: hint
        for hint in enrichment["line_item_hints"]
    }
    for index, item in enumerate(extracted.get("line_items") or []):
        if not isinstance(item, dict):
            continue
        description = item.get("description") or ""
        quantity = item.get("quantity")
        unit_price = item.get("unit_price")
        amount = item.get("amount")
        line_number = index + 1
        hint = hints_by_number.get(line_number, {})
        lines.append(
            f"Line item {line_number}: "
            f"{description}; quantity {quantity if quantity is not None else ''}; "
            f"unit price {unit_price if unit_price is not None else ''}; "
            f"amount {amount if amount is not None else ''}; "
            f"product type {hint.get('product_type') or ''}; "
            f"related terms: {', '.join(hint.get('search_terms', []))}"
        )
        product_terms = [
            term for term in (
                description,
                hint.get("product_type"),
                *hint.get("search_terms", []),
            )
            if isinstance(term, str) and term.strip()
        ]
        if product_terms:
            products = ", ".join(dict.fromkeys(product_terms))
            lines.append(
                f"This invoice contains a product: {products}. "
                f"This invoice has products related to: {products}."
            )
    return "\n".join(lines)
