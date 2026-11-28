"""Read a digital PO from the PDF's text layer. No OCR and no AI model.

This only produces text values. The normal parsers and checks judge them, and
anything not found is left blank for the user. It never guesses a value.
"""

import io
import logging
import re

import pdfplumber

logger = logging.getLogger("app.extract")

MAX_PAGES = 10
MAX_ROWS = 100
COLUMN_GAP = 8  # points. A wider space than this starts a new column.

AMOUNT = r"(?:(?:₹|Rs\.?|INR)\s*)?\d[\d,]*(?:\.\d+)?(?:\s*/-)?"
DATE = r"(\d{1,2}[-/.]\d{1,2}[-/.]\d{4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})"

PO_NUMBER = re.compile(
    r"(?:\bP\.?\s?O\.?\s*(?:Number|No\.?|#)|"
    r"\b(?:Purchase\s+)?Order\s+(?:Number|No\.?))"
    r"\s*[:\-]?\s*((?=\S*\d)[A-Z0-9][A-Z0-9/\-]{2,39})",
    re.IGNORECASE,
)
PO_DATE = (
    re.compile(r"\b(?:P\.?O\.?|Order)\s*Date\s*[:\-]?\s*" + DATE, re.IGNORECASE),
    re.compile(r"^Date\s*[:\-]\s*" + DATE, re.IGNORECASE | re.MULTILINE),
)
VENDOR = re.compile(
    r"^(?:Vendor|Supplier)(?:\s+Name)?\s*:\s*(.+?)(?=\s{2,}|$)",
    re.IGNORECASE | re.MULTILINE,
)
TOTAL = re.compile(
    r"\b(?:PO\s*Total|Grand\s*Total|Order\s*Total)\b\s*:?\s*(" + AMOUNT + r")\s*$",
    re.IGNORECASE,
)
ITEM = re.compile(
    r"^(?:\d{1,3}\s+)?"  # an optional serial number column
    r"(?P<sku>[A-Z]{1,8}[-/]?\d[A-Z0-9\-/]*)\s+"
    r"(?P<description>.+?)\s+"
    r"(?P<quantity>\d[\d,]*(?:\.\d+)?)\s+"
    r"(?P<unit_price>" + AMOUNT + r")\s+"
    r"(?P<line_total>" + AMOUNT + r")$"
)
KNOWN_WORDS = ("purchase order", "vendor", "supplier", "total", "po ")


def _rows(page) -> list[tuple[float, str]]:
    """Rebuild each printed row from word positions: (left edge, text).

    A wide gap becomes two spaces, which shows where one column ends.
    """
    grouped: list[tuple[float, list]] = []
    for word in sorted(page.extract_words(), key=lambda w: (w["top"], w["x0"])):
        if grouped and abs(word["top"] - grouped[-1][0]) < 3:
            grouped[-1][1].append(word)
        else:
            grouped.append((word["top"], [word]))
    rows = []
    for _, words in grouped:
        words.sort(key=lambda w: w["x0"])
        text, right = "", None
        for word in words:
            if right is not None:
                text += "  " if word["x0"] - right > COLUMN_GAP else " "
            text += word["text"]
            right = word["x1"]
        rows.append((words[0]["x0"], text))
    return rows


def looks_readable(text: str) -> bool:
    """Is the text meaningful? A garbled layer has plenty of text but no sense."""
    letters = [c for c in text if not c.isspace()]
    if len(letters) < 40:
        return False
    normal = sum(1 for c in letters if c.isascii() or c == "₹")
    lowered = " ".join(text.lower().split())
    return normal / len(letters) >= 0.85 and any(w in lowered for w in KNOWN_WORDS)


def _line_items(rows: list[tuple[float, str]]) -> tuple[list[dict], list[str]]:
    items, warnings = [], []
    in_table, left_edge = False, 0.0
    for x, text in rows:
        lowered = text.lower()
        if "sku" in lowered and ("qty" in lowered or "quantity" in lowered):
            in_table, left_edge = True, x
            continue
        if not in_table:
            continue
        if re.search(r"\b(?:sub\s*-?\s*total|total)\b.*\d", lowered):
            in_table = False
            continue
        match = ITEM.match(" ".join(text.split()))
        if match:
            items.append(match.groupdict())
        elif items and x > left_edge + 20 and not re.search(r"₹|\bINR\b|\bRs\b", text):
            # Indented text without money is a wrapped description.
            items[-1]["description"] += " " + " ".join(text.split())
        else:
            warnings.append(f"A table row could not be read: {text[:80]}")
    return items[:MAX_ROWS], warnings


def parse_rows(rows: list[tuple[float, str]]) -> dict | None:
    """Return the values found, or None if the PDF cannot be read automatically."""
    text = "\n".join(row for _, row in rows)
    if not looks_readable(text):
        return None

    def first(*patterns):
        for pattern in patterns:
            match = pattern.search(text)
            if match:
                return " ".join(match.group(1).split())
        return ""

    totals = [m.group(1) for _, row in rows if (m := TOTAL.search(row))]
    header = {
        "po_number": first(PO_NUMBER),
        "po_date": first(*PO_DATE),
        "vendor_name": first(VENDOR),
        "document_total": totals[-1] if totals else "",
    }
    lines, warnings = _line_items(rows)
    # Readable text that holds none of the PO fields is no use either.
    if not lines and sum(1 for value in header.values() if value) < 2:
        return None
    return {"header": header, "lines": lines, "warnings": warnings}


def read_pdf_text(data: bytes) -> dict | None:
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if len(pdf.pages) > MAX_PAGES:
                return None
            rows = [row for page in pdf.pages for row in _rows(page)]
        return parse_rows(rows)
    except Exception as exc:  # a broken or locked file must not crash the request
        logger.warning("PDF could not be read: %s", type(exc).__name__)
        return None
