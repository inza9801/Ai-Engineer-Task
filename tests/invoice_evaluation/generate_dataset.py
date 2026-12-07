import csv
import io
import json
from pathlib import Path

import fitz
import xlwt
from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFilter, ImageFont


ROOT = Path(__file__).resolve().parent
FONT_PATH = Path(r"C:\Windows\Fonts\arial.ttf")
IMAGE_SIZE = (1654, 2339)
DOCUMENTS = []


def validation_errors(missing_fields=(), anomaly_codes=()):
    errors = [
        {"code": "missing_field", "field": field}
        for field in missing_fields
    ]
    anomaly_fields = {
        "tax_rate_mismatch": "tax_rate",
        "line_amount_mismatch": "line_items[1].amount",
        "subtotal_mismatch": "subtotal",
        "total_mismatch": "total",
    }
    errors.extend(
        {"code": code, "field": anomaly_fields[code]}
        for code in anomaly_codes
    )
    return errors


def invoice_record(invoice_number, variant="complete", duplicate_group=None):
    if duplicate_group:
        duplicate_data = {
            "duplicate-alpha": {
                "invoice_number": "DUP-ALPHA-001",
                "invoice_date": "2026-02-10",
                "supplier_name": "Common Sample Supplier Alpha",
                "customer_name": "Common Sample Customer",
                "currency": "USD",
                "subtotal": "120.00",
                "tax": "12.00",
                "tax_rate": "0.10",
                "total": "132.00",
                "line_items": [{
                    "description": "Alpha demonstration item",
                    "quantity": "3",
                    "unit_price": "40.00",
                    "amount": "120.00",
                }],
            },
            "duplicate-beta": {
                "invoice_number": "DUP-BETA-001",
                "invoice_date": "2026-02-11",
                "supplier_name": "Common Sample Supplier Beta",
                "customer_name": "Common Sample Customer",
                "currency": "USD",
                "subtotal": "250.00",
                "tax": "25.00",
                "tax_rate": "0.10",
                "total": "275.00",
                "line_items": [{
                    "description": "Beta demonstration item",
                    "quantity": "5",
                    "unit_price": "50.00",
                    "amount": "250.00",
                }],
            },
        }
        return {
            "expected_extraction": duplicate_data[duplicate_group],
            "missing_fields": [],
            "anomaly_labels": ["cross_file_duplicate"],
            "expected_validation_errors": [],
            "duplicate_group": duplicate_group,
        }

    data = {
        "invoice_number": invoice_number,
        "invoice_date": "2026-02-10",
        "supplier_name": "Northwind Sample Supplies",
        "customer_name": "Fabrikam Demo Buyer",
        "currency": "USD",
        "subtotal": "100.00",
        "tax": "10.00",
        "tax_rate": "0.10",
        "total": "110.00",
        "line_items": [{
            "description": "Demo Widget",
            "quantity": "2",
            "unit_price": "50.00",
            "amount": "100.00",
        }],
    }
    missing_fields = []
    anomaly_codes = []

    if variant == "missing_one_tax":
        missing_fields = ["customer_name"]
        data["customer_name"] = None
        data["tax"] = "20.00"
        data["total"] = "120.00"
        anomaly_codes = ["tax_rate_mismatch"]
    elif variant == "missing_two_line":
        missing_fields = ["customer_name", "invoice_date"]
        data["customer_name"] = None
        data["invoice_date"] = None
        data["subtotal"] = "90.00"
        data["tax"] = "9.00"
        data["total"] = "99.00"
        data["line_items"][0]["amount"] = "90.00"
        anomaly_codes = ["line_amount_mismatch"]
    elif variant == "missing_three_totals":
        missing_fields = ["customer_name", "invoice_date", "currency"]
        data["customer_name"] = None
        data["invoice_date"] = None
        data["currency"] = None
        data["subtotal"] = "110.00"
        data["tax"] = "11.00"
        data["total"] = "130.00"
        anomaly_codes = ["subtotal_mismatch", "total_mismatch"]

    anomaly_labels = list(anomaly_codes)
    if missing_fields:
        anomaly_labels.insert(0, "missing_values")
    return {
        "expected_extraction": data,
        "missing_fields": missing_fields,
        "anomaly_labels": anomaly_labels,
        "expected_validation_errors": validation_errors(
            missing_fields,
            anomaly_codes,
        ),
        "duplicate_group": None,
    }


FIELD_LABELS = [
    ("invoice_number", "Invoice Number"),
    ("invoice_date", "Invoice Date"),
    ("supplier_name", "Supplier"),
    ("customer_name", "Customer"),
    ("currency", "Currency"),
    ("subtotal", "Subtotal"),
    ("tax", "Tax"),
    ("tax_rate", "Tax Rate"),
    ("total", "Total"),
]


def value_for_display(field, value):
    if value is None:
        return ""
    if field == "tax_rate":
        return f"{float(value) * 100:g}%"
    return str(value)


def invoice_rows(invoice):
    expected = invoice["expected_extraction"]
    rows = [
        [label, value_for_display(field, expected[field])]
        for field, label in FIELD_LABELS
        if expected[field] is not None
    ]
    rows.append(["Description", "Quantity", "Unit Price", "Amount"])
    for item in expected["line_items"]:
        rows.append([
            item["description"],
            item["quantity"],
            item["unit_price"],
            item["amount"],
        ])
    return rows


def invoice_lines(invoice):
    rows = invoice_rows(invoice)
    lines = ["INVOICE"]
    for row in rows:
        lines.append(" | ".join(str(value) for value in row))
    return lines


def render_invoice_image(invoice, blur_radius=0):
    image = Image.new("RGB", IMAGE_SIZE, "white")
    draw = ImageDraw.Draw(image)
    title_font = ImageFont.truetype(str(FONT_PATH), 70)
    body_font = ImageFont.truetype(str(FONT_PATH), 45)
    draw.text((125, 110), "INVOICE", font=title_font, fill="#111111")

    y = 260
    for line in invoice_lines(invoice)[1:]:
        draw.text((130, y), line, font=body_font, fill="#111111")
        y += 86

    if blur_radius:
        image = image.filter(ImageFilter.GaussianBlur(radius=blur_radius))
    return image


def add_manifest_document(filename, file_format, kind, invoices):
    DOCUMENTS.append({
        "filename": filename,
        "file_format": file_format,
        "kind": kind,
        "expected_status": "completed",
        "invoices": invoices,
    })


def attach_unit(record, unit, image_quality=None):
    record["unit"] = unit
    if image_quality:
        record["image_quality"] = image_quality
    return record


def write_single_pdf(path, invoice):
    pdf = fitz.open()
    page = pdf.new_page(width=595, height=842)
    page.insert_textbox(
        fitz.Rect(60, 65, 535, 760),
        "\n".join(invoice_lines(invoice)),
        fontname="helv",
        fontsize=16,
        lineheight=1.55,
    )
    pdf.save(path)
    pdf.close()


def write_digital_pdf(path, invoices):
    pdf = fitz.open()
    for invoice in invoices:
        page = pdf.new_page(width=595, height=842)
        page.insert_textbox(
            fitz.Rect(60, 65, 535, 760),
            "\n".join(invoice_lines(invoice)),
            fontname="helv",
            fontsize=16,
            lineheight=1.55,
        )
    pdf.save(path)
    pdf.close()


def write_scanned_pdf(path, invoices):
    pdf = fitz.open()
    for index, invoice in enumerate(invoices):
        image = render_invoice_image(
            invoice,
            blur_radius=0.55 if index == 1 else 0.2,
        )
        image_buffer = io.BytesIO()
        image.save(image_buffer, format="PNG")
        page = pdf.new_page(width=595, height=842)
        page.insert_image(page.rect, stream=image_buffer.getvalue())
    pdf.save(path)
    pdf.close()


def write_image(path, invoice, file_format, blur_radius=0):
    image = render_invoice_image(invoice, blur_radius)
    if file_format == "jpg":
        image.save(path, format="JPEG", quality=94, optimize=True)
    elif file_format == "png":
        image.save(path, format="PNG", optimize=True)
    else:
        image.save(path, format="TIFF", compression="tiff_lzw")


def write_xlsx(path, worksheets):
    workbook = Workbook()
    workbook.remove(workbook.active)
    for sheet_name, invoice in worksheets:
        sheet = workbook.create_sheet(sheet_name[:31])
        for row in invoice_rows(invoice):
            sheet.append(row)
    workbook.save(path)


def write_xls(path, sheet_name, invoice):
    workbook = xlwt.Workbook()
    sheet = workbook.add_sheet(sheet_name[:31])
    for row_index, row in enumerate(invoice_rows(invoice)):
        for column_index, value in enumerate(row):
            sheet.write(row_index, column_index, str(value))
    workbook.save(str(path))


def write_csv(path, invoice):
    expected = invoice["expected_extraction"]
    fieldnames = [
        "invoice_number",
        "invoice_date",
        "supplier_name",
        "customer_name",
        "currency",
        "subtotal",
        "tax",
        "tax_rate",
        "total",
        "line_item_description",
        "quantity",
        "unit_price",
        "line_amount",
    ]
    row = {
        key: "" if expected.get(key) is None else expected[key]
        for key in fieldnames
    }
    item = expected["line_items"][0]
    row.update({
        "tax_rate": value_for_display("tax_rate", expected["tax_rate"]),
        "line_item_description": item["description"],
        "quantity": item["quantity"],
        "unit_price": item["unit_price"],
        "line_amount": item["amount"],
    })
    with path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerow(row)


def write_single_document(filename, file_format, invoice, blur_radius=0):
    path = ROOT / filename
    if file_format == "pdf":
        write_single_pdf(path, invoice)
    elif file_format in {"jpg", "png", "tiff"}:
        write_image(path, invoice, file_format, blur_radius)
    elif file_format == "xlsx":
        write_xlsx(path, [("Invoice", invoice)])
    elif file_format == "xls":
        write_xls(path, "Invoice", invoice)
    elif file_format == "csv":
        write_csv(path, invoice)
    else:
        raise ValueError(f"Unsupported fixture format: {file_format}")


def single_file_fixtures():
    formats = [
        ("pdf", ".pdf"),
        ("jpg", ".jpg"),
        ("png", ".png"),
        ("tiff", ".tiff"),
        ("xlsx", ".xlsx"),
        ("xls", ".xls"),
        ("csv", ".csv"),
    ]
    variants = [
        ("01_complete", "complete"),
        ("02_missing1_tax_mismatch", "missing_one_tax"),
        ("03_missing2_line_mismatch", "missing_two_line"),
        ("04_missing3_total_mismatch", "missing_three_totals"),
        ("05_cross_format_duplicate", "duplicate"),
    ]

    for file_format, suffix in formats:
        for index, (case_name, variant) in enumerate(variants, start=1):
            duplicate_group = None
            if variant == "duplicate":
                duplicate_group = (
                    "duplicate-alpha"
                    if file_format in {"pdf", "jpg", "xlsx", "csv"}
                    else "duplicate-beta"
                )
            invoice_number = f"EVAL-{file_format.upper()}-{case_name.upper()}"
            record = invoice_record(
                invoice_number,
                variant,
                duplicate_group,
            )
            blur_radius = (
                0.65
                if index == 1 and file_format in {"jpg", "png", "tiff"}
                else 0
            )
            filename = f"{file_format}_{case_name}{suffix}"
            write_single_document(filename, file_format, record, blur_radius)
            attach_unit(
                record,
                "page 1" if file_format == "pdf" else (
                    "sheet Invoice"
                    if file_format in {"xlsx", "xls"}
                    else "image"
                    if file_format in {"jpg", "png", "tiff"}
                    else "CSV document"
                ),
                "mild_blur" if blur_radius else None,
            )
            add_manifest_document(filename, file_format, "single", [record])


def multipage_fixtures():
    page_variants = [
        ("missing_one_tax", "missing1_tax_mismatch"),
        ("missing_two_line", "missing2_line_mismatch"),
        ("missing_three_totals", "missing3_total_mismatch"),
    ]

    for file_number, variants in enumerate(
        (
            page_variants,
            [
                ("complete", "complete"),
                ("duplicate-alpha", "duplicate"),
                ("complete", "complete"),
            ],
        ),
        start=1,
    ):
        invoices = []
        for page_number, (variant_or_group, case_name) in enumerate(variants, start=1):
            group = variant_or_group if variant_or_group.startswith("duplicate-") else None
            variant = "duplicate" if group else variant_or_group
            record = invoice_record(
                f"EVAL-PDF-MULTI-{file_number}-{page_number}",
                variant,
                group,
            )
            attach_unit(record, f"page {page_number}")
            invoices.append(record)
        filename = f"digital_multipage_pdf_{file_number:02}.pdf"
        write_digital_pdf(ROOT / filename, invoices)
        add_manifest_document(filename, "pdf", "digital_multipage_pdf", invoices)

    for file_number, variants in enumerate(
        (
            page_variants,
            [
                ("complete", "complete"),
                ("duplicate-beta", "duplicate"),
                ("complete", "complete"),
            ],
        ),
        start=1,
    ):
        invoices = []
        for page_number, (variant_or_group, _case_name) in enumerate(variants, start=1):
            group = variant_or_group if variant_or_group.startswith("duplicate-") else None
            variant = "duplicate" if group else variant_or_group
            record = invoice_record(
                f"EVAL-SCAN-MULTI-{file_number}-{page_number}",
                variant,
                group,
            )
            attach_unit(
                record,
                f"page {page_number}",
                "mild_blur" if page_number == 2 else "clear_scan",
            )
            invoices.append(record)
        filename = f"scanned_multipage_pdf_{file_number:02}.pdf"
        write_scanned_pdf(ROOT / filename, invoices)
        add_manifest_document(filename, "pdf", "scanned_multipage_pdf", invoices)


def multisheet_fixtures():
    sheet_variants = [
        ("missing_one_tax", "missing1_tax_mismatch"),
        ("missing_two_line", "missing2_line_mismatch"),
        ("missing_three_totals", "missing3_total_mismatch"),
    ]
    workbook_variants = [
        sheet_variants,
        [
            ("complete", "complete"),
            ("duplicate-alpha", "duplicate"),
            ("complete", "complete"),
        ],
    ]

    for workbook_number, variants in enumerate(workbook_variants, start=1):
        worksheets = []
        for sheet_number, (variant_or_group, _case_name) in enumerate(variants, start=1):
            group = variant_or_group if variant_or_group.startswith("duplicate-") else None
            variant = "duplicate" if group else variant_or_group
            record = invoice_record(
                f"EVAL-XLSX-MULTI-{workbook_number}-{sheet_number}",
                variant,
                group,
            )
            attach_unit(record, f"sheet Invoice {sheet_number}")
            worksheets.append((f"Invoice {sheet_number}", record))

        filename = f"multipage_excel_{workbook_number:02}.xlsx"
        write_xlsx(ROOT / filename, worksheets)
        add_manifest_document(
            filename,
            "xlsx",
            "multi_sheet_workbook",
            [record for _, record in worksheets],
        )


def write_failure_fixtures():
    cases = [
        {
            "filename": "failure_corrupt.pdf",
            "file_format": "pdf",
            "content": b"This is not a PDF file.",
            "stage": "worker",
            "message": "PDF",
        },
        {
            "filename": "failure_corrupt.png",
            "file_format": "png",
            "content": b"This is not a PNG image.",
            "stage": "worker",
            "message": "image",
        },
        {
            "filename": "failure_corrupt.xlsx",
            "file_format": "xlsx",
            "content": b"This is not an XLSX workbook.",
            "stage": "worker",
            "message": "workbook",
        },
        {
            "filename": "failure_corrupt.xls",
            "file_format": "xls",
            "content": b"This is not an XLS workbook.",
            "stage": "worker",
            "message": "workbook",
        },
        {
            "filename": "failure_corrupt.csv",
            "file_format": "csv",
            "content": b"\xff\xfe",
            "stage": "worker",
            "message": "decode",
        },
        {
            "filename": "failure_empty.csv",
            "file_format": "csv",
            "content": b"",
            "stage": "upload",
            "message": "empty",
        },
        {
            "filename": "failure_unsupported.txt",
            "file_format": "txt",
            "content": b"Unsupported file type fixture.",
            "stage": "upload",
            "message": "Unsupported file type",
        },
    ]

    protected_path = ROOT / "failure_password_protected.pdf"
    protected_pdf = fitz.open()
    protected_pdf.new_page().insert_text((72, 72), "Protected evaluation fixture")
    protected_pdf.save(
        protected_path,
        encryption=fitz.PDF_ENCRYPT_AES_256,
        user_pw="evaluation-password",
        owner_pw="evaluation-owner",
    )
    protected_pdf.close()
    cases.append({
        "filename": protected_path.name,
        "file_format": "pdf",
        "stage": "worker",
        "message": "Password-protected",
    })

    for case in cases:
        if "content" in case:
            (ROOT / case["filename"]).write_bytes(case["content"])
        DOCUMENTS.append({
            "filename": case["filename"],
            "file_format": case["file_format"],
            "kind": "failure_scenario",
            "expected_status": "failed",
            "failure_stage": case["stage"],
            "expected_failure_message_contains": case["message"],
            "invoices": [],
        })


def build_manifest():
    duplicate_groups = {}
    format_counts = {}
    invoice_count = 0
    for document in DOCUMENTS:
        if document["expected_status"] != "completed":
            continue
        format_counts[document["file_format"]] = (
            format_counts.get(document["file_format"], 0) + 1
        )
        invoice_count += len(document["invoices"])
        for invoice in document["invoices"]:
            group = invoice["duplicate_group"]
            if group:
                duplicate_groups.setdefault(group, []).append({
                    "filename": document["filename"],
                    "unit": invoice["unit"],
                    "file_format": document["file_format"],
                    "invoice_number": invoice["expected_extraction"]["invoice_number"],
                })

    return {
        "dataset_id": "care-guide-invoice-evaluation-v1",
        "synthetic_data": True,
        "physical_document_count": len(DOCUMENTS),
        "successful_document_count": sum(
            document["expected_status"] == "completed" for document in DOCUMENTS
        ),
        "failure_document_count": sum(
            document["expected_status"] == "failed" for document in DOCUMENTS
        ),
        "expected_invoice_count": invoice_count,
        "successful_format_counts": format_counts,
        "duplicate_groups": duplicate_groups,
        "documents": DOCUMENTS,
    }


def main():
    single_file_fixtures()
    multipage_fixtures()
    multisheet_fixtures()
    write_failure_fixtures()
    manifest = build_manifest()
    (ROOT / "ground_truth.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=True) + "\n",
        encoding="utf-8",
    )
    print(
        "Created {} documents, {} invoice records, and {} failure scenarios.".format(
            manifest["physical_document_count"],
            manifest["expected_invoice_count"],
            manifest["failure_document_count"],
        )
    )


if __name__ == "__main__":
    main()
