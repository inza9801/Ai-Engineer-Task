import json
import logging
import re

import httpx

from app.core.config import OLLAMA_MODEL, OLLAMA_URL


logger = logging.getLogger(__name__)


def _terms(value) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    seen = set()
    terms = []
    for item in value:
        if not isinstance(item, str):
            continue
        term = item.strip()
        if term and term.casefold() not in seen:
            seen.add(term.casefold())
            terms.append(term[:120])
    return terms[:30]


def _without_company_names(value: str, company_names: tuple[str, ...]) -> str:
    cleaned = value
    for name in company_names:
        if name.strip():
            cleaned = re.sub(re.escape(name.strip()), " ", cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip(" ,;:-")


def _clean_terms(value, company_names: tuple[str, ...]) -> list[str]:
    return _terms([
        _without_company_names(term, company_names)
        for term in _terms(value)
    ])


def _normalize_line_item_hints(
    value,
    company_names: tuple[str, ...] = (),
) -> list[dict]:
    if not isinstance(value, list):
        return []
    hints_by_number = {}
    for item in value:
        if not isinstance(item, dict):
            continue
        line_number = item.get("line_number")
        description = item.get("description")
        if type(line_number) is not int or line_number < 1:
            continue
        product_type = item.get("product_type")
        if isinstance(product_type, str):
            product_type = _without_company_names(product_type, company_names) or None
        else:
            product_type = None
        if isinstance(description, str):
            description = description.strip()[:500] or None
        else:
            description = None
        current = hints_by_number.setdefault(line_number, {
            "line_number": line_number,
            "description": None,
            "product_type": None,
            "search_terms": [],
        })
        current["description"] = current["description"] or description
        current["product_type"] = current["product_type"] or (
            product_type[:120] if product_type else None
        )
        current["search_terms"] = _terms([
            *current["search_terms"],
            *_clean_terms(item.get("search_terms"), company_names),
        ])
    return [hints_by_number[key] for key in sorted(hints_by_number)]


def normalize_search_enrichment(
    value: dict,
    line_items: list[dict] | None = None,
    company_names: tuple[str, ...] = (),
) -> dict:
    if not isinstance(value, dict):
        value = {}
    candidate_hints = []
    for field in (
        "line_item_hints",
        "supplier_industries",
        "customer_industries",
        "product_categories",
    ):
        candidates = value.get(field)
        if isinstance(candidates, list):
            candidate_hints.extend(
                item
                for item in candidates
                if isinstance(item, dict) and "line_number" in item
            )
    hints = _normalize_line_item_hints(candidate_hints, company_names)
    if line_items is not None:
        hints_by_number = {item["line_number"]: item for item in hints}
        hints = []
        for index, item in enumerate(line_items):
            if not isinstance(item, dict):
                continue
            description = item.get("description")
            if not isinstance(description, str) or not description.strip():
                continue
            generated = hints_by_number.get(index + 1, {})
            hints.append({
                "line_number": index + 1,
                "description": description.strip()[:500],
                "product_type": generated.get("product_type") or description.strip()[:120],
                "search_terms": generated.get("search_terms", []),
            })
    product_categories = _clean_terms(value.get("product_categories"), company_names)
    if not product_categories:
        product_categories = _terms([
            hint["product_type"]
            for hint in hints
            if hint.get("product_type")
        ])
    return {
        "supplier_industries": _clean_terms(value.get("supplier_industries"), company_names),
        "customer_industries": _clean_terms(value.get("customer_industries"), company_names),
        "product_categories": product_categories,
        "search_terms": _clean_terms(value.get("search_terms"), company_names),
        "line_item_hints": hints,
    }


async def generate_search_enrichment(extracted: dict) -> dict:
    line_items = extracted.get("line_items") or []
    source = {
        "supplier_name": extracted.get("supplier_name"),
        "customer_name": extracted.get("customer_name"),
        "line_items": [
            {"line_number": index + 1, "description": item.get("description")}
            for index, item in enumerate(line_items)
            if isinstance(item, dict) and item.get("description")
        ],
    }
    if not source["supplier_name"] and not source["customer_name"] and not source["line_items"]:
        return normalize_search_enrichment(
            {},
            line_items,
            (extracted.get("supplier_name") or "", extracted.get("customer_name") or ""),
        )

    prompt = (
        "Create search-only semantic hints for this invoice. Use only evidence in the "
        "supplier name, customer name, and item descriptions. Classify supplier and "
        "customer industries separately when the evidence supports it. For every "
        "numbered line item, return exactly one line_item_hints entry with the same "
        "one-based line_number, a concise product_type, and useful related search_terms. "
        "Keep each hint tied only to that line item's description. For example, a "
        "wireless mouse may be a computer mouse / pointing device / computer accessory. "
        "Also provide concise document-level product_categories and company search_terms. "
        "Do not invent invoice facts, brands, or products. If a category is uncertain, "
        "leave it out. These hints are search-only, not verified invoice data. Return "
        "JSON only with supplier_industries, customer_industries, product_categories, "
        "search_terms, and line_item_hints. Each line_item_hints entry has line_number, "
        "product_type, and search_terms.\n\n"
        + json.dumps(source, ensure_ascii=False)
    )
    try:
        async with httpx.AsyncClient(timeout=60) as client:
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
            response_data = response.json()
            message = response_data.get("message", {}) if isinstance(response_data, dict) else {}
            content = message.get("content", "") if isinstance(message, dict) else ""
        parsed = json.loads(content)
        if not isinstance(parsed, dict):
            raise ValueError("Semantic enrichment response must be a JSON object")
        return normalize_search_enrichment(
            parsed,
            line_items,
            (extracted.get("supplier_name") or "", extracted.get("customer_name") or ""),
        )
    except (httpx.HTTPError, json.JSONDecodeError, ValueError, TypeError) as exc:
        logger.warning("Could not generate semantic search hints: %s", exc)
        return normalize_search_enrichment(
            {},
            line_items,
            (extracted.get("supplier_name") or "", extracted.get("customer_name") or ""),
        )
