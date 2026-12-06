import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx

from app.core.config import OLLAMA_MODEL, OLLAMA_URL
from app.schemas.invoice import Invoice, LineItem
from app.services.document_service import (
    decimal_value,
    extract_text,
    read_pdf_pages,
    read_spreadsheet_text,
)


INVOICE_FIELDS = {
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "customer_name",
    "subtotal",
    "tax",
    "tax_rate",
    "total",
    "currency",
    "line_items",
    "uncertain_fields",
}


def parse_llm_json(raw: str) -> dict:
    result = json.loads(raw.strip())
    if not isinstance(result, dict):
        raise ValueError("Ollama response must be a JSON object")
    return result


async def ollama_extract(text: str) -> dict:
    prompt = (
        "You are an invoice information extraction system. Interpret the document "
        "semantically, including tables and alternate labels (for example Bill Ref "
        "means invoice_number, Vendor means supplier_name, Net Amount means subtotal, "
        "VAT means tax, and Gross means total). Apply the same output schema to PDFs, "
        "images, CSV, XLS, and XLSX. A workbook can contain multiple invoices; return "
        "one invoice object per identifiable invoice, and do not treat unrelated "
        "worksheets as the same invoice.\n"
        "Return a JSON object with exactly one key, invoices, containing an array of "
        "objects with exactly these keys: invoice_number, invoice_date, supplier_name, "
        "customer_name, subtotal, tax, tax_rate, total, currency, line_items, "
        "uncertain_fields. Each line item has description, quantity, unit_price, "
        "amount. Use JSON numbers for numeric values, ISO YYYY-MM-DD for dates, null "
        "for missing or uncertain scalar values, [] for missing line_items, and [] "
        "for uncertain_fields when extraction is certain. Put the names of fields "
        "that are ambiguous or partially read in uncertain_fields. Never calculate "
        "or infer a missing value. Preserve values and currency from the source. "
        "Tax rates may be any percentage; return them as a fraction (7.5% => 0.075). "
        "Return valid JSON only.\n\nDOCUMENT:\n" + text[:30000]
    )
    async with httpx.AsyncClient(timeout=180) as client:
        response = await client.post(
            f"{OLLAMA_URL}/api/chat",
            json={
                "model": OLLAMA_MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
                "format": "json",
            },
        )
        response.raise_for_status()
        return parse_llm_json(response.json()["message"]["content"])


def normalize_invoice(raw: dict) -> Invoice:
    uncertain_fields = raw.get("uncertain_fields") or []
    if not isinstance(uncertain_fields, list):
        raise ValueError("uncertain_fields must be an array")
    uncertain = {field for field in uncertain_fields if isinstance(field, str)}
    for field in ("subtotal", "tax", "tax_rate", "total"):
        value = raw.get(field)
        if value is not None and decimal_value(value) is None:
            uncertain.add(field)

    invoice_date = raw.get("invoice_date")
    if isinstance(invoice_date, str):
        try:
            invoice_date = date.fromisoformat(invoice_date)
        except ValueError:
            invoice_date = None
            uncertain.add("invoice_date")

    line_items = raw.get("line_items") or []
    if not isinstance(line_items, list):
        raise ValueError("line_items must be an array")
    items = []
    for index, item in enumerate(line_items):
        if not isinstance(item, dict):
            uncertain.add(f"line_items[{index + 1}]")
            continue
        for field in ("quantity", "unit_price", "amount"):
            value = item.get(field)
            if value is not None and decimal_value(value) is None:
                uncertain.add(f"line_items[{index + 1}].{field}")
        items.append(LineItem(
            description=item.get("description"),
            quantity=decimal_value(item.get("quantity")),
            unit_price=decimal_value(item.get("unit_price")),
            amount=decimal_value(item.get("amount")),
        ))

    tax_rate = decimal_value(raw.get("tax_rate"))
    if tax_rate is not None and tax_rate > Decimal("1"):
        tax_rate /= Decimal("100")

    return Invoice(
        invoice_number=raw.get("invoice_number"),
        invoice_date=invoice_date,
        supplier_name=raw.get("supplier_name"),
        customer_name=raw.get("customer_name"),
        currency=raw.get("currency"),
        subtotal=decimal_value(raw.get("subtotal")),
        tax=decimal_value(raw.get("tax")),
        tax_rate=tax_rate,
        total=decimal_value(raw.get("total")),
        line_items=items,
        uncertain_fields=sorted(uncertain),
    )


def extract_invoice_objects(result: dict) -> list[dict]:
    invoices = result.get("invoices")
    if invoices is None and INVOICE_FIELDS.intersection(result):
        invoices = [result]
    if not isinstance(invoices, list) or not all(isinstance(item, dict) for item in invoices):
        raise ValueError("Ollama response must contain an invoices array")
    return invoices


def chunk_pdf_pages(pages: list[str], max_chars: int = 30000) -> list[str]:
    if max_chars < 1:
        raise ValueError("max_chars must be positive")

    chunks = []
    current_parts = []
    current_size = 0

    for page in pages:
        remaining = page.strip()
        while remaining:
            separator_size = 2 if current_parts else 0
            available = max_chars - current_size - separator_size
            if available <= 0:
                chunks.append("\n\n".join(current_parts))
                current_parts = []
                current_size = 0
                continue

            part = remaining[:available]
            current_parts.append(part)
            current_size += len(part) + separator_size
            remaining = remaining[len(part):]
            if remaining:
                chunks.append("\n\n".join(current_parts))
                current_parts = []
                current_size = 0

    if current_parts:
        chunks.append("\n\n".join(current_parts))
    return chunks


async def extract_invoice(path: Path) -> tuple[list[Invoice], str]:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        chunks = chunk_pdf_pages(read_pdf_pages(path))
        source_type = "pdf"
    elif suffix in {".csv", ".xlsx", ".xls"}:
        text, source_type = read_spreadsheet_text(path), "spreadsheet"
        chunks = [text]
    else:
        text, source_type = extract_text(path)
        if source_type == "unsupported":
            raise ValueError(f"Unsupported file type: {suffix or 'no extension'}")
        chunks = [text]

    if not any(chunk.strip() for chunk in chunks):
        raise ValueError("No readable document text was extracted")

    invoices = []
    for chunk in chunks:
        if chunk.strip():
            result = await ollama_extract(chunk)
            invoices.extend(
                normalize_invoice(item)
                for item in extract_invoice_objects(result)
            )
    return invoices, source_type
