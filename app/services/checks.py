"""Reading typed values, and the checks a PO must pass before it can be submitted."""

import re
from datetime import date, datetime
from decimal import Decimal

TOLERANCE_PAISE = 100  # 1 rupee
MAX_PAISE = 10**15
MONEY = re.compile(
    r"^(?:₹|rs\.?|inr)?\s*(\d[\d,]*(?:\.\d+)?)\s*(?:/-)?$", re.IGNORECASE
)
NUMBER = re.compile(r"^\d[\d,]*(?:\.\d+)?$")
DATE_FORMATS = ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y")


def parse_money(value: str) -> int:
    """'₹1,24,500.00', 'Rs. 124500' and 'INR 1,24,500' all give 12450000 paise."""
    match = MONEY.match(value.strip())
    if not match:
        raise ValueError("is not a valid amount")
    paise = Decimal(match.group(1).replace(",", "")) * 100
    if paise != paise.to_integral_value():
        raise ValueError("has a fraction of a paisa")
    if paise >= MAX_PAISE:
        raise ValueError("is too large")
    return int(paise)


def parse_quantity(value: str) -> Decimal:
    if not NUMBER.match(value.strip()):
        raise ValueError("is not a valid number")
    number = Decimal(value.strip().replace(",", ""))
    if number >= 10**9 or number != number.quantize(Decimal("0.001")):
        raise ValueError("must be under 1,000,000,000 with at most 3 decimals")
    return number


def parse_date(value: str) -> date:
    """Day comes first. The database stores a real date (ISO)."""
    for pattern in DATE_FORMATS:
        try:
            return datetime.strptime(value.strip(), pattern).date()
        except ValueError:
            pass
    raise ValueError("must look like 15-11-2026 or 15 Nov 2026")


def line_total_calculated(lines) -> int | None:
    totals = [line.line_total_paise for line in lines]
    if not totals or any(value is None for value in totals):
        return None
    return sum(totals)


def submit_problems(po, lines) -> list[str]:
    problems = []
    for label, value in (
        ("PO number", po.po_number),
        ("PO date", po.po_date),
        ("Vendor name", po.vendor_name),
        ("PO total", po.document_total_paise),
    ):
        if value is None or value == "":
            problems.append(f"{label} is required.")
    if po.document_total_paise is not None and po.document_total_paise <= 0:
        problems.append("PO total must be more than zero.")

    for number, line in enumerate(lines, start=1):
        values = (line.quantity, line.unit_price_paise, line.line_total_paise)
        if any(value is None for value in values):
            problems.append(f"Line {number}: quantity, price and total are required.")
            continue
        if line.quantity <= 0 or line.unit_price_paise <= 0:
            problems.append(f"Line {number}: quantity and price must be positive.")
        expected = line.quantity * line.unit_price_paise
        if abs(expected - line.line_total_paise) > TOLERANCE_PAISE:
            problems.append(f"Line {number}: quantity × price differs from line total.")

    calculated = line_total_calculated(lines)
    if calculated is not None and po.document_total_paise is not None:
        if abs(calculated - po.document_total_paise) > TOLERANCE_PAISE:
            problems.append("The line totals do not add up to the PO total.")
    return problems
