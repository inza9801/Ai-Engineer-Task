import logging

from bson import ObjectId
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException

from app.core.database import documents, invoices
from app.core.security import require_admin
from app.schemas.invoice import Invoice
from app.services.invoice_matching import (
    compare_invoice_fields,
    same_invoice_record,
)
from app.services.validation_service import add_related_review_errors, validate_invoice
from app.services.search_service import (
    SemanticIndexError,
    generate_search_enrichment,
    index_invoice,
    normalize_search_enrichment,
    remove_invoice_from_index,
)


router = APIRouter(
    prefix="/api/invoices",
    tags=["invoices"],
    dependencies=[Depends(require_admin)],
)
logger = logging.getLogger(__name__)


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


async def refresh_corrected_invoice_index(
    invoice_id: str,
    document_id: str,
    extracted: dict,
    source_filename: str | None,
) -> None:
    invoice_object_id = ObjectId(invoice_id)
    if not await invoices.find_one({"_id": invoice_object_id}):
        return
    search_enrichment = await generate_search_enrichment(extracted)
    await invoices.update_one(
        {"_id": invoice_object_id},
        {"$set": {"search_enrichment": search_enrichment}},
    )
    if not await invoices.find_one({"_id": invoice_object_id}):
        return
    try:
        await index_invoice(
            invoice_id,
            document_id,
            extracted,
            source_filename,
            search_enrichment,
        )
    except SemanticIndexError as exc:
        logger.warning("Semantic index update failed for corrected invoice %s: %s", invoice_id, exc)
        error = str(exc)
        try:
            await remove_invoice_from_index(invoice_id)
        except SemanticIndexError as cleanup_error:
            logger.exception("Could not remove stale semantic data for invoice %s", invoice_id)
            error = f"{error}; stale index cleanup failed: {cleanup_error}"
        await invoices.update_one(
            {"_id": invoice_object_id},
            {"$set": {
                "semantic_index_status": "failed",
                "semantic_index_error": error,
            }},
        )
        return

    if not await invoices.find_one({"_id": invoice_object_id}):
        try:
            await remove_invoice_from_index(invoice_id)
        except SemanticIndexError:
            logger.exception("Could not remove semantic data for deleted invoice %s", invoice_id)
        return

    await invoices.update_one(
        {"_id": invoice_object_id},
        {"$set": {
            "semantic_index_status": "indexed",
            "semantic_index_error": None,
        }},
    )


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
async def correct_invoice(invoice_id: str, payload: Invoice, background_tasks: BackgroundTasks):
    try:
        oid = ObjectId(invoice_id)
    except Exception:
        raise HTTPException(404, "Invoice not found")
    record = await invoices.find_one({"_id": oid})
    if not record:
        raise HTTPException(404, "Invoice not found")

    extracted = payload.model_dump(mode="json")
    validation = validate_invoice(payload)
    search_enrichment = normalize_search_enrichment(
        {},
        extracted.get("line_items") or [],
        (extracted.get("supplier_name") or "", extracted.get("customer_name") or ""),
    )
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
        "semantic_index_status": "pending",
        "semantic_index_error": None,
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

    background_tasks.add_task(
        refresh_corrected_invoice_index,
        str(oid),
        str(record["document_id"]),
        extracted,
        record.get("source_filename"),
    )

    document_validation_status = await refresh_document_review_status(record["document_id"])
    return {
        "id": invoice_id,
        "extracted": extracted,
        "validation": validation,
        "review_status": review_status,
        "document_validation_status": document_validation_status,
        "semantic_index_status": "pending",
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


@router.delete("/{invoice_id}")
async def delete_invoice(invoice_id: str):
    try:
        oid = ObjectId(invoice_id)
    except Exception:
        raise HTTPException(404, "Invoice not found")
    record = await invoices.find_one({"_id": oid})
    if not record:
        raise HTTPException(404, "Invoice not found")

    document = await documents.find_one({"_id": record["document_id"]})
    if not document:
        raise HTTPException(404, "Source document not found")
    if document.get("status") == "processing":
        raise HTTPException(409, "Wait for document processing to finish before deleting this invoice.")

    try:
        await remove_invoice_from_index(str(oid))
    except SemanticIndexError as exc:
        raise HTTPException(503, str(exc)) from exc

    related_records = await invoices.find({
        "cross_document_comparisons.invoice_id": str(oid),
    }).to_list(length=None)
    changed_document_ids = set()
    for related in related_records:
        if related["_id"] == oid:
            continue
        comparisons = [
            item
            for item in related.get("cross_document_comparisons", [])
            if item.get("invoice_id") != str(oid)
        ]
        validation = validate_invoice(Invoice.model_validate(related["extracted"]))
        add_related_review_errors(validation, comparisons)
        review_status = (
            "requires_review"
            if validation["requires_manual_review"]
            else "approved"
            if related.get("review_status") == "approved"
            else "pending_review"
        )
        await invoices.update_one(
            {"_id": related["_id"]},
            {"$set": {
                "cross_document_comparisons": comparisons,
                "validation": validation,
                "review_status": review_status,
            }},
        )
        changed_document_ids.add(related["document_id"])

    result = await invoices.delete_one({"_id": oid})
    if result.deleted_count == 0:
        raise HTTPException(404, "Invoice not found")

    await documents.update_one(
        {"_id": record["document_id"]},
        {"$pull": {"invoice_ids": oid}},
    )
    remaining_invoices = await invoices.find(
        {"document_id": record["document_id"]}
    ).to_list(length=1)
    document_empty = not remaining_invoices
    if document_empty:
        await documents.update_one(
            {"_id": record["document_id"]},
            {"$set": {"hidden_from_workspace": True}},
        )
    document_validation_status = await refresh_document_review_status(record["document_id"])
    changed_document_ids.add(record["document_id"])
    for changed_document_id in changed_document_ids:
        if changed_document_id != record["document_id"]:
            await refresh_document_review_status(changed_document_id)

    return {
        "id": invoice_id,
        "deleted": True,
        "document_id": str(record["document_id"]),
        "document_empty": document_empty,
        "document_validation_status": document_validation_status,
    }
