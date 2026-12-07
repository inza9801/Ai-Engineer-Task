import asyncio
import json
import math
import re
import statistics
import subprocess
import sys
import time
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO_ROOT = ROOT.parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
TESTS_ROOT = REPO_ROOT / "tests"
sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import OLLAMA_MODEL
from app.schemas.invoice import Invoice
from app.services.extraction_service import extract_invoice
from app.services.invoice_matching import same_invoice_record
from app.services.validation_service import validate_invoice


MANIFEST_PATH = ROOT / "ground_truth.json"
PROGRESS_PATH = ROOT / "evaluation_progress.json"
RESULTS_PATH = ROOT / "evaluation_results.json"
REPORT_PATH = ROOT / "evaluation_report.md"
PYTEST_OUTPUT_PATH = ROOT / "automated_test_results.txt"

SCALAR_FIELDS = (
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "customer_name",
    "subtotal",
    "tax",
    "tax_rate",
    "total",
    "currency",
)
LINE_ITEM_FIELDS = ("description", "quantity", "unit_price", "amount")


def json_default(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"Cannot serialize {type(value).__name__}")


def write_json(path, value):
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=True, default=json_default) + "\n",
        encoding="utf-8",
    )


def serialize_invoice(invoice: Invoice):
    return {
        "invoice_number": invoice.invoice_number,
        "invoice_date": json_default(invoice.invoice_date) if invoice.invoice_date else None,
        "supplier_name": invoice.supplier_name,
        "customer_name": invoice.customer_name,
        "currency": invoice.currency,
        "subtotal": str(invoice.subtotal) if invoice.subtotal is not None else None,
        "tax": str(invoice.tax) if invoice.tax is not None else None,
        "tax_rate": str(invoice.tax_rate) if invoice.tax_rate is not None else None,
        "total": str(invoice.total) if invoice.total is not None else None,
        "line_items": [
            {
                "description": item.description,
                "quantity": str(item.quantity) if item.quantity is not None else None,
                "unit_price": str(item.unit_price) if item.unit_price is not None else None,
                "amount": str(item.amount) if item.amount is not None else None,
            }
            for item in invoice.line_items
        ],
        "uncertain_fields": invoice.uncertain_fields,
    }


def normalize_for_comparison(value, field):
    if value is None:
        return None
    if field == "invoice_date":
        if isinstance(value, (date, datetime)):
            return value.isoformat()
        return date.fromisoformat(str(value)).isoformat()
    if field in {
        "subtotal",
        "tax",
        "tax_rate",
        "total",
        "quantity",
        "unit_price",
        "amount",
    }:
        return Decimal(str(value))
    return " ".join(str(value).split()).casefold()


def values_match(expected, actual, field):
    try:
        expected_value = normalize_for_comparison(expected, field)
        actual_value = normalize_for_comparison(actual, field)
    except (ValueError, ArithmeticError):
        return False
    return expected_value == actual_value


def field_comparison(expected_invoice, actual_invoice):
    comparisons = []
    expected = expected_invoice["expected_extraction"]
    actual = actual_invoice or {}

    for field in SCALAR_FIELDS:
        comparisons.append((
            field,
            actual_invoice is not None
            and values_match(expected.get(field), actual.get(field), field),
        ))

    expected_items = expected.get("line_items", [])
    actual_items = actual.get("line_items", [])
    for item_index, expected_item in enumerate(expected_items):
        actual_item = actual_items[item_index] if item_index < len(actual_items) else None
        for field in LINE_ITEM_FIELDS:
            comparisons.append((
                f"line_items.{field}",
                actual_item is not None
                and values_match(
                    expected_item.get(field),
                    actual_item.get(field),
                    field,
                ),
            ))
    line_item_count_matches = (
        actual_invoice is not None
        and len(expected_items) == len(actual_items)
    )
    exact = line_item_count_matches and all(matched for _, matched in comparisons)
    return comparisons, line_item_count_matches, exact


def run_automated_tests():
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            str(TESTS_ROOT),
        ],
        cwd=BACKEND_ROOT,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    output = (completed.stdout or "") + (completed.stderr or "")
    PYTEST_OUTPUT_PATH.write_text(output, encoding="utf-8")
    summary_lines = re.findall(r"^\d+ (?:passed|failed|error|skipped).*$", output, re.MULTILINE)
    return {
        "command": "python -m pytest -q tests",
        "exit_code": completed.returncode,
        "passed": completed.returncode == 0,
        "summary": summary_lines[-1] if summary_lines else "No pytest summary found",
        "output_file": PYTEST_OUTPUT_PATH.name,
    }


def expected_validation_pairs(document):
    pairs = set()
    for invoice_index, invoice in enumerate(document["invoices"]):
        for error in invoice["expected_validation_errors"]:
            pairs.add((
                document["filename"],
                invoice_index,
                error["code"],
                error["field"],
            ))
    return pairs


def actual_validation_pairs(document, actual_invoices):
    pairs = set()
    errors_by_invoice = []
    for invoice_index, invoice in enumerate(actual_invoices):
        errors = validate_invoice(invoice)["errors"]
        errors_by_invoice.append([
            {
                "code": error["code"],
                "field": error["field"],
                "message": error["message"],
            }
            for error in errors
        ])
        for error in errors:
            pairs.add((
                document["filename"],
                invoice_index,
                error["code"],
                error["field"],
            ))
    return pairs, errors_by_invoice


async def evaluate_document(document):
    path = ROOT / document["filename"]
    started = time.perf_counter()
    error = None
    source_type = None
    actual_invoices = []
    try:
        actual_invoices, source_type = await extract_invoice(path)
        actual_status = "completed"
    except Exception as exc:
        actual_status = "failed"
        error = f"{type(exc).__name__}: {exc}"
    elapsed = time.perf_counter() - started

    actual_serialized = [serialize_invoice(invoice) for invoice in actual_invoices]
    expected_count = len(document["invoices"])
    count_matches = len(actual_invoices) == expected_count
    expected_status = document["expected_status"]
    outcome_matches = (
        actual_status == expected_status
        and (expected_status == "failed" or count_matches)
    )
    invoice_results = []
    for invoice_index, expected_invoice in enumerate(document["invoices"]):
        actual = (
            actual_serialized[invoice_index]
            if invoice_index < len(actual_serialized)
            else None
        )
        comparisons, line_count_matches, exact = field_comparison(
            expected_invoice,
            actual,
        )
        invoice_results.append({
            "unit": expected_invoice["unit"],
            "field_matches": {
                field: matched for field, matched in comparisons
            },
            "line_item_count_matches": line_count_matches,
            "exact_match": exact,
        })

    return {
        "filename": document["filename"],
        "file_format": document["file_format"],
        "kind": document["kind"],
        "expected_status": expected_status,
        "actual_status": actual_status,
        "expected_invoice_count": expected_count,
        "actual_invoice_count": len(actual_invoices),
        "invoice_count_matches": count_matches,
        "outcome_matches": outcome_matches,
        "source_type": source_type,
        "duration_seconds": round(elapsed, 3),
        "error": error,
        "actual_invoices": actual_serialized,
        "invoice_comparisons": invoice_results,
        "actual_validation_errors": actual_validation_pairs(
            document,
            actual_invoices,
        )[1],
    }


def summarize_duplicate_groups(manifest, document_results):
    result_by_name = {
        result["filename"]: result
        for result in document_results
    }
    summary = {}
    for group_name, references in manifest["duplicate_groups"].items():
        records = []
        complete = True
        for reference in references:
            result = result_by_name.get(reference["filename"])
            if result is None:
                complete = False
                break
            document = next(
                item for item in manifest["documents"]
                if item["filename"] == reference["filename"]
            )
            invoice_index = next(
                index
                for index, invoice in enumerate(document["invoices"])
                if invoice["unit"] == reference["unit"]
            )
            if invoice_index >= len(result["actual_invoices"]):
                complete = False
                break
            records.append(result["actual_invoices"][invoice_index])

        match = complete and len(records) == len(references) and all(
            same_invoice_record(records[0], candidate)
            for candidate in records[1:]
        )
        summary[group_name] = {
            "expected_copies": len(references),
            "all_copies_extracted": complete,
            "all_extracted_copies_match": match,
            "filenames": [reference["filename"] for reference in references],
        }
    return summary


def calculate_metrics(manifest, document_results):
    field_stats = {}
    exact_records = 0
    expected_records = 0
    line_item_counts_correct = 0
    expected_errors = set()
    actual_errors = set()

    result_by_name = {
        result["filename"]: result
        for result in document_results
    }

    for document in manifest["documents"]:
        if document["expected_status"] != "completed":
            continue
        result = result_by_name[document["filename"]]
        expected_errors.update(expected_validation_pairs(document))
        for invoice_index, expected_invoice in enumerate(document["invoices"]):
            expected_records += 1
            comparison = result["invoice_comparisons"][invoice_index]
            exact_records += int(comparison["exact_match"])
            line_item_counts_correct += int(
                comparison["line_item_count_matches"]
            )
            for field, matched in comparison["field_matches"].items():
                stats = field_stats.setdefault(
                    field,
                    {"correct": 0, "total": 0},
                )
                stats["total"] += 1
                stats["correct"] += int(matched)

            actual_list = result["actual_invoices"]
            if invoice_index < len(actual_list):
                for error in result["actual_validation_errors"][invoice_index]:
                    actual_errors.add((
                        document["filename"],
                        invoice_index,
                        error["code"],
                        error["field"],
                    ))

    true_positives = len(expected_errors & actual_errors)
    false_positives = len(actual_errors - expected_errors)
    false_negatives = len(expected_errors - actual_errors)
    precision = (
        true_positives / (true_positives + false_positives)
        if true_positives + false_positives
        else 1.0
    )
    recall = (
        true_positives / (true_positives + false_negatives)
        if true_positives + false_negatives
        else 1.0
    )
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision + recall
        else 0.0
    )

    valid_documents = [
        document for document in manifest["documents"]
        if document["expected_status"] == "completed"
    ]
    expected_failures = [
        document for document in manifest["documents"]
        if document["expected_status"] == "failed"
    ]
    valid_successes = sum(
        result_by_name[document["filename"]]["actual_status"] == "completed"
        and result_by_name[document["filename"]]["invoice_count_matches"]
        for document in valid_documents
    )
    recognized_failures = sum(
        result_by_name[document["filename"]]["actual_status"] == "failed"
        for document in expected_failures
    )
    outcome_matches = sum(
        result["outcome_matches"] for result in document_results
    )
    failures = sum(
        result["actual_status"] == "failed" for result in document_results
    )
    durations = [result["duration_seconds"] for result in document_results]
    sorted_durations = sorted(durations)
    p95_index = max(0, math.ceil(0.95 * len(sorted_durations)) - 1)

    return {
        "document_count": len(document_results),
        "valid_document_count": len(valid_documents),
        "expected_failure_count": len(expected_failures),
        "valid_document_success_count": valid_successes,
        "valid_document_success_rate": valid_successes / len(valid_documents),
        "expected_failure_recognition_count": recognized_failures,
        "expected_failure_recognition_rate": (
            recognized_failures / len(expected_failures)
        ),
        "overall_outcome_match_count": outcome_matches,
        "overall_outcome_match_rate": outcome_matches / len(document_results),
        "observed_failure_count": failures,
        "observed_failure_rate": failures / len(document_results),
        "expected_invoice_count": expected_records,
        "exact_invoice_count": exact_records,
        "exact_invoice_rate": exact_records / expected_records,
        "field_accuracy": {
            field: {
                **stats,
                "accuracy": stats["correct"] / stats["total"],
            }
            for field, stats in sorted(field_stats.items())
        },
        "overall_field_correct": sum(
            stats["correct"] for stats in field_stats.values()
        ),
        "overall_field_total": sum(
            stats["total"] for stats in field_stats.values()
        ),
        "overall_field_accuracy": (
            sum(stats["correct"] for stats in field_stats.values())
            / sum(stats["total"] for stats in field_stats.values())
        ),
        "line_item_count_accuracy": line_item_counts_correct / expected_records,
        "validation_error_metrics": {
            "true_positives": true_positives,
            "false_positives": false_positives,
            "false_negatives": false_negatives,
            "precision": precision,
            "recall": recall,
            "f1": f1,
        },
        "processing_time_seconds": {
            "total": round(sum(durations), 3),
            "mean_per_document": round(statistics.mean(durations), 3),
            "median_per_document": round(statistics.median(durations), 3),
            "p95_per_document": round(sorted_durations[p95_index], 3),
            "min_per_document": round(min(durations), 3),
            "max_per_document": round(max(durations), 3),
        },
        "duplicate_groups": summarize_duplicate_groups(
            manifest,
            document_results,
        ),
    }


def percent(value):
    return f"{value * 100:.2f}%"


def render_report(results):
    metrics = results["metrics"]
    tests = results["automated_tests"]
    duration = metrics["processing_time_seconds"]
    lines = [
        "# Invoice Dataset Evaluation",
        "",
        f"- **Run time (UTC):** {results['run_at_utc']}",
        f"- **Dataset:** `{results['dataset_id']}`",
        f"- **Extraction model:** `{results['model']}`",
        f"- **Automated tests:** {'PASS' if tests['passed'] else 'FAIL'} - {tests['summary']}",
        "",
        "## Dataset outcomes",
        "",
        f"- Documents evaluated: {metrics['document_count']}",
        f"- Valid documents: {metrics['valid_document_count']}",
        f"- Expected failure fixtures: {metrics['expected_failure_count']}",
        f"- Valid-document success: {metrics['valid_document_success_count']}/"
        f"{metrics['valid_document_count']} "
        f"({percent(metrics['valid_document_success_rate'])})",
        f"- Expected failures correctly rejected: "
        f"{metrics['expected_failure_recognition_count']}/"
        f"{metrics['expected_failure_count']} "
        f"({percent(metrics['expected_failure_recognition_rate'])})",
        f"- Expected document outcomes matched: "
        f"{metrics['overall_outcome_match_count']}/{metrics['document_count']} "
        f"({percent(metrics['overall_outcome_match_rate'])})",
        f"- Observed failed extraction rate: {metrics['observed_failure_count']}/"
        f"{metrics['document_count']} ({percent(metrics['observed_failure_rate'])})",
        "",
        "## Extraction accuracy",
        "",
        f"- Exact invoice records: {metrics['exact_invoice_count']}/"
        f"{metrics['expected_invoice_count']} "
        f"({percent(metrics['exact_invoice_rate'])})",
        f"- Exact field matches: {metrics['overall_field_correct']}/"
        f"{metrics['overall_field_total']} "
        f"({percent(metrics['overall_field_accuracy'])})",
        f"- Line-item count accuracy: {percent(metrics['line_item_count_accuracy'])}",
        "",
        "| Field | Correct | Total | Accuracy |",
        "| --- | ---: | ---: | ---: |",
    ]
    for field, stats in metrics["field_accuracy"].items():
        lines.append(
            f"| `{field}` | {stats['correct']} | {stats['total']} | "
            f"{percent(stats['accuracy'])} |"
        )

    validation = metrics["validation_error_metrics"]
    lines.extend([
        "",
        "## Validation",
        "",
        f"- Error-pair precision: {percent(validation['precision'])}",
        f"- Error-pair recall: {percent(validation['recall'])}",
        f"- Error-pair F1: {percent(validation['f1'])}",
        f"- True positives / false positives / false negatives: "
        f"{validation['true_positives']} / {validation['false_positives']} / "
        f"{validation['false_negatives']}",
        "",
        "## Duplicate groups",
        "",
        "This compares extracted duplicate-group records using the application's "
        "invoice matching rules; it does not simulate database processing order.",
        "",
        "| Group | Copies expected | All copies extracted | All copies match |",
        "| --- | ---: | --- | --- |",
    ])
    for group, data in metrics["duplicate_groups"].items():
        lines.append(
            f"| `{group}` | {data['expected_copies']} | "
            f"{data['all_copies_extracted']} | "
            f"{data['all_extracted_copies_match']} |"
        )

    lines.extend([
        "",
        "## Processing time",
        "",
        "Measured around document parsing/OCR and Ollama extraction. It excludes "
        "upload time, queue waiting, database writes, and semantic indexing.",
        "",
        f"- Total: {duration['total']:.3f} seconds",
        f"- Mean per document: {duration['mean_per_document']:.3f} seconds",
        f"- Median per document: {duration['median_per_document']:.3f} seconds",
        f"- 95th percentile per document: {duration['p95_per_document']:.3f} seconds",
        f"- Minimum / maximum: {duration['min_per_document']:.3f} / "
        f"{duration['max_per_document']:.3f} seconds",
        "",
        "## Automated tests and scope",
        "",
        f"The test suite command exited with code `{tests['exit_code']}`. Full output "
        f"is saved in [{tests['output_file']}]({tests['output_file']}).",
        "The evaluation runner invokes the application's real PDF/OCR, spreadsheet, "
        "Ollama extraction, and invoice validation functions on the synthetic corpus. "
        "It does not upload documents or write evaluation records to MongoDB.",
        "The full per-document predictions, errors, timings, and comparisons are "
        "saved in `evaluation_results.json`.",
        "",
    ])
    return "\n".join(lines)


async def run_evaluation():
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    test_results = run_automated_tests()

    progress = {"dataset_id": manifest["dataset_id"], "documents": []}
    if PROGRESS_PATH.exists():
        previous = json.loads(PROGRESS_PATH.read_text(encoding="utf-8"))
        if previous.get("dataset_id") == manifest["dataset_id"]:
            progress = previous
    completed_names = {
        result["filename"] for result in progress["documents"]
    }

    evaluation_started = time.perf_counter()
    for document in manifest["documents"]:
        if document["filename"] in completed_names:
            continue
        result = await evaluate_document(document)
        progress["documents"].append(result)
        write_json(PROGRESS_PATH, progress)
        print(
            "{}/{} {}: {} invoices in {:.2f}s{}".format(
                len(progress["documents"]),
                len(manifest["documents"]),
                result["filename"],
                result["actual_invoice_count"],
                result["duration_seconds"],
                f" ({result['error']})" if result["error"] else "",
            ),
            flush=True,
        )

    total_wall_time = time.perf_counter() - evaluation_started
    results = {
        "run_at_utc": datetime.now(timezone.utc).isoformat(),
        "dataset_id": manifest["dataset_id"],
        "model": OLLAMA_MODEL,
        "automated_tests": test_results,
        "evaluation_wall_time_seconds": round(total_wall_time, 3),
        "metrics": calculate_metrics(manifest, progress["documents"]),
        "documents": progress["documents"],
    }
    write_json(RESULTS_PATH, results)
    REPORT_PATH.write_text(render_report(results), encoding="utf-8")
    PROGRESS_PATH.unlink(missing_ok=True)
    print(f"Saved results to {RESULTS_PATH}")
    print(f"Saved report to {REPORT_PATH}")


if __name__ == "__main__":
    asyncio.run(run_evaluation())
