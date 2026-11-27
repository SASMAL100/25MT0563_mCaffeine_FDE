"""Pure helpers: read PDF text, parse money/dates/quantities, format values for display.

No Flask imports here, so every function can be unit-tested on its own.
"""
import io
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

UNREADABLE_MSG = (
    "This PDF has no readable text layer (it looks like a scan or garbled text). "
    "Fill in the details by hand; the original PDF is still stored."
)

DATE_FORMATS = ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%Y-%m-%d")
CURRENCY = r"(?:INR|Rs\.?|₹)"
AMOUNT = rf"(?:{CURRENCY}\s*)?[\d,]+(?:\.\d+)?"

# Label variants seen in the samples: "PO Number", "P.O. #", "Order No."
PO_LABEL = re.compile(
    r"\b(?:PO\s*Number|P\.?\s*O\.?\s*#|Order\s*No\.?|Purchase\s*Order\s*No\.?)\s*[:#]?\s*([A-Z0-9][A-Z0-9/-]*)",
    re.I,
)
PO_DATE = re.compile(r"\b(?:PO\s*Date|Order\s*Date)\s*:\s*(.+?)(?:\s{2,}|$)", re.I | re.M)
VENDOR = re.compile(r"^\s*Vendor\s*:\s*(.+?)(?:\s{2,}|$)", re.I | re.M)
TOTAL = re.compile(rf"\b(?:PO\s*TOTAL|Grand\s*Total)\s*:?\s*({AMOUNT})", re.I)
# SKU, description, qty, unit price, line total - the columns are separated by runs of spaces.
ROW = re.compile(rf"^\s*([A-Z]{{2,4}}-\d{{2,6}})\s{{2,}}(.+?)\s{{2,}}(\d[\d,]*)\s+({AMOUNT})\s+({AMOUNT})\s*$")
READABLE_HINT = re.compile(r"PURCHASE\s+ORDER|PO\s*Number|P\.?\s*O\.?\s*#|Order\s*No", re.I)


def parse_money(raw):
    """'₹1,24,500.00', 'Rs. 124500', 'INR 1,24,500', '124,500' -> 12450000 paise. None if invalid."""
    if raw is None:
        return None
    text = re.sub(r"^\s*(?:INR|Rs\.?|₹)\s*", "", str(raw), flags=re.I).replace(",", "").strip()
    try:
        value = Decimal(text)
        if not value.is_finite() or value != value.quantize(Decimal("0.01")):
            return None  # more than two decimals is not a money amount
    except InvalidOperation:
        return None
    return int(value * 100)


def parse_qty(raw):
    text = str(raw or "").replace(",", "").strip()
    return int(text) if re.fullmatch(r"-?\d+", text) else None


def parse_date(raw):
    """Day-first dates: 15-11-2026, 15/11/2026, 15.11.2026, 15 Nov 2026."""
    text = re.sub(r"\s+", " ", str(raw or "")).strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def looks_readable(text):
    """A garbled text layer has no PO wording and mostly non-text symbols, so reject it."""
    compact = re.sub(r"\s", "", text)
    if not compact or not READABLE_HINT.search(text):
        return False
    plausible = sum(
        1 for c in compact if (c.isascii() and (c.isalnum() or c in ".,:;/-#()|&'\"")) or c == "₹"
    )
    return plausible / len(compact) >= 0.95


def _first(pattern, text):
    match = pattern.search(text)
    return match.group(1).strip() if match else None


def _rows(text):
    rows, open_row = [], False
    for raw in text.splitlines():
        match = ROW.match(raw)
        if match:
            rows.append({
                "row": len(rows),
                "sku": match[1],
                "description": match[2].strip(),
                "quantity": parse_qty(match[3]),
                "unit_price_paise": parse_money(match[4]),
                "line_total_paise": parse_money(match[5]),
            })
            open_row = True
            continue
        if re.search(r"\bTOTAL\b", raw, re.I):
            open_row = False
            continue
        stripped = raw.strip()
        # A description that wraps: an indented line of words with no colon, right after a row.
        if open_row and stripped and raw.startswith(" " * 8) and re.match(r"[A-Za-z]", stripped) and ":" not in stripped:
            rows[-1]["description"] = f"{rows[-1]['description']} {stripped}"
    return rows


def extract_po(text):
    """Turn PDF text into header and line values. Returns a dict with readable, message, header, lines."""
    header = {"po_number": None, "po_date": None, "vendor_name": None, "total_paise": None}
    if not looks_readable(text):
        return {"readable": False, "message": UNREADABLE_MSG, "header": header, "lines": []}
    number = _first(PO_LABEL, text)
    header = {
        "po_number": number.upper() if number else None,
        "po_date": parse_date(_first(PO_DATE, text)),
        "vendor_name": _first(VENDOR, text),
        "total_paise": parse_money(_first(TOTAL, text)),
    }
    return {"readable": True, "message": None, "header": header, "lines": _rows(text)}


def pdf_text(data):
    """Text layer of a digital PDF, layout-preserved so table columns stay on one line."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        raise ValueError("encrypted PDFs are not supported")
    return "\n".join(page.extract_text(extraction_mode="layout") or "" for page in reader.pages[:20])


def fmt_inr(paise):
    if paise is None:
        return ""
    sign = "-" if paise < 0 else ""
    rupees, paisa = divmod(abs(paise), 100)
    digits = str(rupees)
    if len(digits) > 3:  # Indian grouping: 1,24,500
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join(groups) + "," + tail
    return f"{sign}₹{digits}.{paisa:02d}"


def paise_to_str(paise):
    """Plain decimal for the input boxes, e.g. 12450000 -> '124500.00'."""
    if paise is None:
        return ""
    sign = "-" if paise < 0 else ""
    rupees, paisa = divmod(abs(paise), 100)
    return f"{sign}{rupees}.{paisa:02d}"


def fmt_date(value):
    return value.strftime("%d-%m-%Y") if value else ""
