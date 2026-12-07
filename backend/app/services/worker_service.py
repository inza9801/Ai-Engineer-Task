import re
import logging
from datetime import datetime, timezone
from pathlib import Path

from bson import ObjectId

from app.core.database import documents, invoices, processing_history
from app.schemas.invoice import Invoice
from app.services.extraction_service import extract_invoice
from app.services.invoice_matching import (
    compare_invoice_fields,
    same_invoice_identity,
    same_invoice_record,
)
from app.services.search_service import (
    SemanticIndexError,
    bson_safe,
    generate_search_enrichment,
    index_invoice,
)
from app.services.validation_service import validate_invoice


logger = logging.getLogger(__name__)


def add_comparison_errors(validation: dict, mismatches: list[dict]) -> None:
    validation["errors"] = [
        error for error in validation["errors"]
        if error.get("code") != "cross_document_mismatch"
    ]
    for mismatch in mismatches:
        validation["errors"].append({
            "code": "cross_document_mismatch",
            "field": mismatch["field"],
            "message": (
                f"{mismatch['field'].replace('_', ' ').capitalize()} differs across "
                f"related documents: "
                f"{mismatch['current_value'] if mismatch['current_value'] is not None else 'missing'} vs "
                f"{mismatch['compared_value'] if mismatch['compared_value'] is not None else 'missing'}. "
                "Verify both source documents."
            ),
            "expected": mismatch["compared_value"],
            "actual": mismatch["current_value"],
        })
    if mismatches:
        validation["valid"] = False
        validation["requires_manual_review"] = True


def duplicate_invoice_error(invoice_number: str, other_filename: str | None) -> dict:
    other_file = other_filename or "another uploaded document"
    return {
        "code": "duplicate_invoice",
        "field": "invoice_number",
        "message": (
            f"Potential duplicate invoice {invoice_number} matches an invoice in "
            f"{other_file}. Review both records to confirm whether they are separate "
            "invoices or duplicate uploads."
        ),
    }


def deduplicate_extracted_invoices(extracted: list[Invoice]) -> list[Invoice]:
    unique = []
    for candidate in extracted:
        candidate_data = bson_safe(candidate.model_dump())
        duplicate_index = next(
            (
                index
                for index, existing in enumerate(unique)
                if candidate.line_items == existing.line_items
                and same_invoice_record(
                    candidate_data,
                    bson_safe(existing.model_dump()),
                )
            ),
            None,
        )
        if duplicate_index is None:
            unique.append(candidate)
            continue

        existing = unique[duplicate_index]
        if len(validate_invoice(candidate)["errors"]) < len(validate_invoice(existing)["errors"]):
            unique[duplicate_index] = candidate
    return unique


async def process_document(document_id: str):
    oid = ObjectId(document_id)
    document = await documents.find_one({"_id": oid})
    if not document:
        return

    started = datetime.now(timezone.utc)
    await documents.update_one({"_id": oid}, {"$set": {"status": "processing", "updated_at": started}})
    await processing_history.insert_one({
        "document_id": oid,
        "event": "processing_started",
        "started_at": started,
    })

    try:
        path = Path(document["storage_path"])
        extracted, source_type = await extract_invoice(path)
        if path.suffix.lower() not in {".pdf", ".xls", ".xlsx"}:
            extracted = deduplicate_extracted_invoices(extracted)
        if not extracted:
            raise ValueError("No extractable invoice record found")

        invoice_ids = []
        needs_review = False
        for extracted_invoice in extracted:
            validation = validate_invoice(extracted_invoice)
            extracted_data = bson_safe(extracted_invoice.model_dump())
            existing_records = []
            if extracted_invoice.invoice_number:
                existing_records = await invoices.find({
                    "document_id": {"$ne": oid},
                    "extracted.invoice_number": {
                        "$regex": f"^\\s*{re.escape(extracted_invoice.invoice_number.strip())}\\s*$",
                        "$options": "i",
                    },
                }).to_list(length=500)

            comparisons = []
            comparison_mismatches = []
            prior_updates = []
            for existing in existing_records:
                if not same_invoice_identity(extracted_data, existing):
                    continue
                existing_data = existing.get("extracted", {})
                mismatches = compare_invoice_fields(extracted_data, existing_data)
                duplicate = same_invoice_record(extracted_data, existing)
                comparison_mismatches.extend(mismatches)
                comparisons.append({
                    "document_id": str(existing["document_id"]),
                    "filename": existing.get("source_filename"),
                    "invoice_id": str(existing["_id"]),
                    "mismatches": mismatches,
                    "duplicate": duplicate,
                })
                if duplicate:
                    duplicate_error = duplicate_invoice_error(
                        extracted_invoice.invoice_number,
                        existing.get("source_filename"),
                    )
                    validation["errors"].append(duplicate_error)
                    validation["requires_manual_review"] = True
                    validation["valid"] = False

                old_validation = existing.get("validation", {})
                add_comparison_errors(old_validation, [
                    {
                        "field": mismatch["field"],
                        "current_value": mismatch["compared_value"],
                        "compared_value": mismatch["current_value"],
                    }
                    for mismatch in mismatches
                ])
                if duplicate:
                    old_validation["errors"].append(duplicate_invoice_error(
                        extracted_invoice.invoice_number,
                        document.get("filename"),
                    ))
                    old_validation["requires_manual_review"] = True
                    old_validation["valid"] = False
                old_comparisons = existing.get("cross_document_comparisons", [])
                prior_updates.append((existing, old_validation, old_comparisons, mismatches, duplicate))

            add_comparison_errors(validation, comparison_mismatches)
            record = {
                "document_id": oid,
                "source_type": source_type,
                "source_filename": document.get("filename"),
                "extracted": extracted_data,
                "validation": validation,
                "review_status": (
                    "requires_review" if validation["requires_manual_review"] else "pending_review"
                ),
                "cross_document_comparisons": comparisons,
                "manually_corrected": False,
                "created_at": datetime.now(timezone.utc),
            }
            result = await invoices.insert_one(record)
            invoice_ids.append(str(result.inserted_id))
            for existing, old_validation, old_comparisons, mismatches, duplicate in prior_updates:
                old_comparisons = [
                    comparison for comparison in old_comparisons
                    if comparison.get("invoice_id") != str(result.inserted_id)
                ]
                old_comparisons.append({
                    "document_id": str(oid),
                    "filename": document.get("filename"),
                    "invoice_id": str(result.inserted_id),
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
                await invoices.update_one(
                    {"_id": existing["_id"]},
                    {"$set": {
                        "validation": old_validation,
                        "review_status": (
                            "requires_review"
                            if old_validation.get("requires_manual_review")
                            else existing.get("review_status", "pending_review")
                        ),
                        "cross_document_comparisons": old_comparisons,
                    }},
                )
                if mismatches or duplicate:
                    await documents.update_one(
                        {"_id": existing["document_id"]},
                        {"$set": {
                            "validation_status": "requires_review",
                            "updated_at": datetime.now(timezone.utc),
                        }},
                    )

            needs_review = needs_review or validation["requires_manual_review"]

            search_enrichment = await generate_search_enrichment(extracted_data)
            try:
                await invoices.update_one(
                    {"_id": result.inserted_id},
                    {"$set": {"search_enrichment": search_enrichment}},
                )
                await index_invoice(
                    str(result.inserted_id),
                    str(oid),
                    extracted_data,
                    document.get("filename"),
                    search_enrichment,
                )
            except SemanticIndexError as exc:
                logger.warning(
                    "Semantic indexing failed for invoice %s: %s",
                    result.inserted_id,
                    exc,
                )
                await processing_history.insert_one({
                    "document_id": oid,
                    "event": "semantic_index_failed",
                    "started_at": datetime.now(timezone.utc),
                    "error": str(exc),
                    "invoice_id": result.inserted_id,
                })

        status = "completed"
        validation_status = "requires_review" if needs_review else "pending_review"
        finished = datetime.now(timezone.utc)
        await documents.update_one({"_id": oid}, {"$set": {
            "status": status,
            "validation_status": validation_status,
            "invoice_ids": [ObjectId(item) for item in invoice_ids],
            "processed_at": finished,
            "updated_at": finished,
            "failure": None,
        }})
        await processing_history.insert_one({
            "document_id": oid,
            "event": "processing_completed",
            "started_at": started,
            "finished_at": finished,
            "invoice_count": len(extracted),
        })
    except Exception as exc:
        finished = datetime.now(timezone.utc)
        await documents.update_one({"_id": oid}, {"$set": {
            "status": "failed",
            "validation_status": "requires_review",
            "processed_at": finished,
            "updated_at": finished,
            "failure": str(exc),
        }})
        await processing_history.insert_one({
            "document_id": oid,
            "event": "processing_failed",
            "started_at": started,
            "finished_at": finished,
            "error": str(exc),
        })
