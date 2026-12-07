import re

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.security import require_admin
from app.core.database import documents, invoices
from app.services.search_service import SemanticSearchError, semantic_search


router = APIRouter(
    prefix="/api",
    tags=["search"],
    dependencies=[Depends(require_admin)],
)


async def add_document_metadata(records: list[dict]) -> list[dict]:
    document_ids = set()
    for record in records:
        try:
            document_ids.add(ObjectId(str(record["document_id"])))
        except (KeyError, TypeError, InvalidId):
            continue

    documents_by_id = {}
    if document_ids:
        metadata = await documents.find(
            {"_id": {"$in": list(document_ids)}},
            {"filename": 1, "size_bytes": 1, "created_at": 1, "status": 1},
        ).to_list(length=len(document_ids))
        documents_by_id = {str(item["_id"]): item for item in metadata}

    results = []
    for record in records:
        document_id = str(record.get("document_id", ""))
        document = documents_by_id.get(document_id, {})
        filename = document.get("filename") or record.get("source_filename")
        results.append({
            **record,
            "_id": str(record["_id"]),
            "document_id": document_id,
            "filename": filename,
            "source_filename": record.get("source_filename") or filename,
            "size_bytes": document.get("size_bytes"),
            "document_created_at": document.get("created_at"),
            "document_status": document.get("status"),
        })
    return results


@router.get("/search")
async def search(q: str = "", invoice_number: str = "", supplier: str = "", customer: str = "",
                 invoice_date: str = "", status: str = "",
                 limit: int = Query(20, ge=1, le=100), semantic: bool = False):
    if semantic and q:
        try:
            records = await semantic_search(q, limit)
            return {"mode": "semantic", "results": await add_document_metadata(records)}
        except SemanticSearchError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    invoice_query = {}
    if invoice_number:
        invoice_query["extracted.invoice_number"] = {
            "$regex": re.escape(invoice_number),
            "$options": "i",
        }
    if supplier:
        invoice_query["extracted.supplier_name"] = {
            "$regex": re.escape(supplier),
            "$options": "i",
        }
    if customer:
        invoice_query["extracted.customer_name"] = {
            "$regex": re.escape(customer),
            "$options": "i",
        }
    if invoice_date:
        invoice_query["extracted.invoice_date"] = {
            "$regex": re.escape(invoice_date),
            "$options": "i",
        }
    if q:
        query_pattern = {"$regex": re.escape(q), "$options": "i"}
        invoice_query["$or"] = [
            {"extracted.invoice_number": query_pattern},
            {"extracted.invoice_date": query_pattern},
            {"extracted.supplier_name": query_pattern},
            {"extracted.customer_name": query_pattern},
            {"extracted.currency": query_pattern},
            {"extracted.line_items.description": query_pattern},
            {"source_filename": query_pattern},
        ]

    records = await invoices.find(invoice_query).sort("created_at", -1).limit(limit).to_list(length=limit)
    if status:
        document_ids = [record["document_id"] for record in records]
        matching_ids = [
            item["_id"]
            async for item in documents.find({"_id": {"$in": document_ids}, "status": status}, {"_id": 1})
        ]
        records = [record for record in records if record["document_id"] in matching_ids]
    return {"mode": "keyword", "results": await add_document_metadata(records)}
