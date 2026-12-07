import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

import fitz
import numpy as np
import pandas as pd
import pytesseract
from PIL import Image, ImageFilter, ImageOps

from app.core.config import TESSERACT_CMD
from app.schemas.invoice import Invoice, LineItem

pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD


def decimal_value(value):
    if value is None:
        return None
    text = str(value).strip()
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    text = re.sub(r"(?i)^[A-Z]{3}\s*", "", text)
    text = re.sub(r"\s*[A-Z]{3}$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"[$€£¥₹৳%\s,]", "", text)
    if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", text):
        return None
    try:
        result = Decimal(text)
        if not result.is_finite():
            return None
        return -result if negative else result
    except InvalidOperation:
        return None


def read_pdf_pages(path: Path) -> list[str]:
    pages = []
    with fitz.open(path) as pdf:
        if pdf.needs_pass:
            raise ValueError("Password-protected PDFs are not supported")
        for page in pdf:
            text = page.get_text("text").strip()
            if text:
                pages.append(text)
                continue
            pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
            image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            pages.append(pytesseract.image_to_string(image))
    return pages


def read_pdf(path: Path) -> str:
    return "\n".join(read_pdf_pages(path))


def preprocess_image(image: Image.Image) -> Image.Image:
    image = ImageOps.exif_transpose(image).convert("L")
    longest_edge = max(image.size)
    if longest_edge < 1800:
        scale = min(2, 1800 / longest_edge, 4000 / longest_edge)
        if scale > 1:
            image = image.resize(
                (round(image.width * scale), round(image.height * scale)),
                Image.Resampling.LANCZOS,
            )
    image = ImageOps.autocontrast(image).filter(ImageFilter.MedianFilter(size=3))

    analysis = image.copy()
    analysis.thumbnail((1000, 1000))
    pixels = np.asarray(analysis)
    threshold = min(200, int(np.percentile(pixels, 70)))
    if np.count_nonzero(pixels < threshold) < 20:
        return image

    baseline = np.var(np.sum(pixels < threshold, axis=1))
    best_angle, best_score = 0, baseline
    for angle in np.arange(-5, 5.5, 0.5):
        if angle == 0:
            continue
        rotated = analysis.rotate(
            float(angle), resample=Image.Resampling.NEAREST, fillcolor=255
        )
        projection = np.sum(np.asarray(rotated) < threshold, axis=1)
        score = np.var(projection)
        if score > best_score:
            best_angle, best_score = float(angle), score

    if best_angle and best_score > baseline * 1.05:
        image = image.rotate(
            best_angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255
        )
    return image


def read_image(path: Path) -> str:
    with Image.open(path) as image:
        return pytesseract.image_to_string(preprocess_image(image))


def parse_csv(path: Path) -> list[Invoice]:
    frame = pd.read_csv(path)
    invoices = []
    for _, rows in frame.groupby("invoice_number", sort=False):
        first = rows.iloc[0]
        items = [
            LineItem(
                description=None if pd.isna(row.get("description")) else str(row["description"]),
                quantity=decimal_value(row.get("quantity")),
                unit_price=decimal_value(row.get("unit_price")),
                amount=decimal_value(row.get("line_amount")),
            )
            for _, row in rows.iterrows()
        ]
        invoices.append(Invoice(
            invoice_number=str(first["invoice_number"]),
            invoice_date=pd.to_datetime(first["invoice_date"]).date() if pd.notna(first["invoice_date"]) else None,
            supplier_name=None if pd.isna(first.get("supplier_name")) else str(first["supplier_name"]),
            customer_name=None if pd.isna(first.get("customer_name")) else str(first["customer_name"]),
            currency=None if pd.isna(first.get("currency")) else str(first["currency"]),
            subtotal=decimal_value(first.get("subtotal")),
            tax=decimal_value(first.get("tax")),
            total=decimal_value(first.get("total")),
            line_items=items,
        ))
    return invoices


def parse_excel_sheet(frame: pd.DataFrame) -> Invoice:
    values = frame.astype(object).where(pd.notna(frame), None)
    lookup = {}
    for _, row in values.iterrows():
        if len(row) >= 2 and row.iloc[0] is not None:
            key = str(row.iloc[0]).strip()
            lookup[key.lower()] = row.iloc[1]

    line_items = []
    header_row = next((i for i, row in values.iterrows()
                       if str(row.iloc[0]).strip().lower() == "description"), None)
    if header_row is not None:
        for _, row in values.iloc[header_row + 1:].iterrows():
            description = row.iloc[0]
            if description is None or str(description).strip().lower() in {"", "subtotal", "tax", "total"}:
                continue
            if len(row) < 4:
                break
            line_items.append(LineItem(
                description=str(description),
                quantity=decimal_value(row.iloc[1]),
                unit_price=decimal_value(row.iloc[2]),
                amount=decimal_value(row.iloc[3]),
            ))

    invoice_date = lookup.get("invoice date")
    if hasattr(invoice_date, "date"):
        invoice_date = invoice_date.date()
    elif invoice_date is not None:
        parsed = pd.to_datetime(invoice_date, errors="coerce")
        invoice_date = None if pd.isna(parsed) else parsed.date()

    return Invoice(
        invoice_number=None if lookup.get("invoice number") is None else str(lookup["invoice number"]),
        invoice_date=invoice_date,
        supplier_name=None if lookup.get("supplier") is None else str(lookup["supplier"]),
        customer_name=None if lookup.get("customer") is None else str(lookup["customer"]),
        currency=None if lookup.get("currency") is None else str(lookup["currency"]),
        subtotal=decimal_value(lookup.get("subtotal")),
        tax=decimal_value(lookup.get("tax")),
        total=decimal_value(lookup.get("total")),
        line_items=line_items,
    )


def parse_spreadsheet(path: Path) -> list[Invoice]:
    if path.suffix.lower() == ".csv":
        return parse_csv(path)

    sheets = pd.read_excel(path, sheet_name=None, header=None)
    return [
        parse_excel_sheet(frame)
        for frame in sheets.values()
        if not frame.dropna(how="all").empty
    ]


def read_spreadsheet_text(path: Path) -> str:
    if path.suffix.lower() == ".csv":
        frame = pd.read_csv(path, dtype=str, keep_default_na=False)
        return frame.to_csv(index=False)

    return "\n\n".join(text for _, text in read_spreadsheet_sheets(path))


def read_spreadsheet_sheets(path: Path) -> list[tuple[str, str]]:
    sheets = pd.read_excel(path, sheet_name=None, header=None, dtype=str)
    return [
        (str(name), f"WORKSHEET: {name}\n{frame.to_csv(index=False, header=False)}")
        for name, frame in sheets.items()
        if not frame.dropna(how="all").empty
    ]


def extract_text(path: Path) -> tuple[str, str]:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return read_pdf(path), "pdf"
    if suffix in {".jpg", ".jpeg", ".png", ".tiff", ".tif", ".bmp", ".webp"}:
        return read_image(path), "image"
    if suffix == ".csv" or suffix == ".xlsx" or suffix == ".xls":
        return "", "spreadsheet"
    return "", "unsupported"
