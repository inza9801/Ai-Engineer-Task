import logging

from bson import ObjectId
from fastapi import APIRouter, HTTPException

from app.core.database import documents, invoices
from app.schemas.invoice import Invoice
from app.services.invoice_matching import (
    compare_invoice_fields,
    same_invoice_record,
)
from app.services.validation_service import validate_invoice
from app.services.search_service import (
    SemanticIndexError,
    generate_search_enrichment,
    index_invoice,
    remove_invoice_from_index,
)


router = APIRouter(prefix="/api/invoices", tags=["invoices"])
logger = logging.getLogger(__name__)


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


async def refresh_document_review_status(document_id: ObjectId) -> str:
    records = await invoices.find({"document_id": document_id}).to_list(length=500)
    if any(record.get("validation", {}).get("requires_manual_review") for record in records):
        status = "requires_review"
    elif records and all(record.get("review_status") == "approved" for record in records):
        status = "approved"
    else:
        status = "pending_review"
    await documents.update_one({"_id": document_id}, {"$set": {"validation_status": status}})
    return status


@router.get("/{invoice_id}")
async def get_invoice(invoice_id: str):
    try:
        oid = ObjectId(invoice_id)
    except Exception:
        raise HTTPException(404, "Invoice not found")
    record = await invoices.find_one({"_id": oid})
    if not record:
        raise HTTPException(404, "Invoice not found")
    record["_id"] = str(record["_id"])
    record["document_id"] = str(record["document_id"])
    return record


@router.put("/{invoice_id}")
async def correct_invoice(invoice_id: str, payload: Invoice):
    try:
        oid = ObjectId(invoice_id)
    except Exception:
        raise HTTPException(404, "Invoice not found")
    record = await invoices.find_one({"_id": oid})
    if not record:
        raise HTTPException(404, "Invoice not found")

    extracted = payload.model_dump(mode="json")
    validation = validate_invoice(payload)
    search_enrichment = await generate_search_enrichment(extracted)
    comparisons = []
    related_records = []
    for comparison in record.get("cross_document_comparisons", []):
        try:
            related_id = ObjectId(comparison["invoice_id"])
        except (KeyError, TypeError):
            continue
        related = await invoices.find_one({"_id": related_id})
        if not related:
            continue
        mismatches = compare_invoice_fields(extracted, related.get("extracted", {}))
        comparisons.append({
            **comparison,
            "mismatches": mismatches,
            "duplicate": same_invoice_record(extracted, related),
        })
        related_records.append((related, mismatches, same_invoice_record(extracted, related)))

    add_related_review_errors(validation, comparisons)
    review_status = "requires_review" if validation["requires_manual_review"] else "pending_review"
    await invoices.update_one({"_id": oid}, {"$set": {
        "extracted": extracted,
        "validation": validation,
        "review_status": review_status,
        "cross_document_comparisons": comparisons,
        "manually_corrected": True,
        "search_enrichment": search_enrichment,
    }})

    for related, mismatches, duplicate in related_records:
        related_comparisons = [
            item for item in related.get("cross_document_comparisons", [])
            if item.get("invoice_id") != invoice_id
        ]
        related_comparisons.append({
            "document_id": str(record["document_id"]),
            "filename": record.get("source_filename"),
            "invoice_id": invoice_id,
            "mismatches": [
                {
                    "field": mismatch["field"],
                    "current_value": mismatch["compared_value"],
                    "compared_value": mismatch["current_value"],
                }
                for mismatch in mismatches
            ],
            "duplicate": duplicate,
        })
        related_invoice = Invoice.model_validate(related["extracted"])
        related_validation = validate_invoice(related_invoice)
        add_related_review_errors(related_validation, related_comparisons)
        related_review_status = (
            "requires_review" if related_validation["requires_manual_review"] else "pending_review"
        )
        await invoices.update_one({"_id": related["_id"]}, {"$set": {
            "validation": related_validation,
            "review_status": related_review_status,
            "cross_document_comparisons": related_comparisons,
        }})
        await refresh_document_review_status(related["document_id"])

    search_index_warning = None
    try:
        await index_invoice(
            str(oid),
            str(record["document_id"]),
            extracted,
            record.get("source_filename"),
            search_enrichment,
        )
    except SemanticIndexError as exc:
        logger.warning("Semantic index update failed for corrected invoice %s: %s", oid, exc)
        try:
            await remove_invoice_from_index(str(oid))
        except SemanticIndexError:
            logger.exception("Could not remove stale semantic data for invoice %s", oid)
        search_index_warning = str(exc)

    document_validation_status = await refresh_document_review_status(record["document_id"])
    return {
        "id": invoice_id,
        "extracted": extracted,
        "validation": validation,
        "review_status": review_status,
        "document_validation_status": document_validation_status,
        "semantic_index_warning": search_index_warning,
    }


@router.post("/{invoice_id}/approve")
async def approve_invoice(invoice_id: str):
    try:
        oid = ObjectId(invoice_id)
    except Exception:
        raise HTTPException(404, "Invoice not found")
    record = await invoices.find_one({"_id": oid})
    if not record:
        raise HTTPException(404, "Invoice not found")
    if record.get("validation", {}).get("requires_manual_review"):
        raise HTTPException(409, "Resolve all review findings before approving this invoice")

    await invoices.update_one({"_id": oid}, {"$set": {"review_status": "approved"}})
    document_validation_status = await refresh_document_review_status(record["document_id"])
    return {
        "id": invoice_id,
        "review_status": "approved",
        "document_validation_status": document_validation_status,
    }
