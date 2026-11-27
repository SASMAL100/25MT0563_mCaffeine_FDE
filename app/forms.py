"""Turn form fields into values, and PO values back into form fields."""
from .parser import fmt_date, paise_to_str, parse_date, parse_money, parse_qty

BLANK_ROW = {"sku": "", "description": "", "quantity": "", "unit_price": "", "line_total": ""}
EXTRA_ROWS = 3  # blank rows offered for new line items


def read_form(form):
    """Form fields -> (header values, line values). Blank rows are dropped but keep their row number."""
    header = {
        "po_number": (form.get("po_number") or "").strip().upper() or None,
        "po_date": parse_date(form.get("po_date")),
        "vendor_name": (form.get("vendor_name") or "").strip() or None,
        "total_paise": parse_money(form.get("total")),
    }
    columns = zip(form.getlist("sku"), form.getlist("description"), form.getlist("quantity"),
                  form.getlist("unit_price"), form.getlist("line_total"))
    lines = []
    for row, (sku, desc, qty, unit, amount) in enumerate(columns):
        if not any(v.strip() for v in (sku, desc, qty, unit, amount)):
            continue
        lines.append({
            "row": row,
            "sku": sku.strip() or None,
            "description": desc.strip() or None,
            "quantity": parse_qty(qty),
            "unit_price_paise": parse_money(unit),
            "line_total_paise": parse_money(amount),
        })
    return header, lines


def posted_to_form(form):
    """Raw posted strings, for redisplaying a form after an error."""
    header = {key: form.get(key, "") for key in ("po_number", "po_date", "vendor_name", "total")}
    rows = [
        {"sku": s, "description": d, "quantity": q, "unit_price": u, "line_total": t}
        for s, d, q, u, t in zip(form.getlist("sku"), form.getlist("description"), form.getlist("quantity"),
                                 form.getlist("unit_price"), form.getlist("line_total"))
    ]
    return header, rows or [dict(BLANK_ROW)] * EXTRA_ROWS


def po_to_form(po):
    header = {"po_number": po.po_number or "", "po_date": fmt_date(po.po_date),
              "vendor_name": po.vendor_name or "", "total": paise_to_str(po.total_paise)}
    rows = [
        {"sku": line.sku or "", "description": line.description or "",
         "quantity": "" if line.quantity is None else str(line.quantity),
         "unit_price": paise_to_str(line.unit_price_paise), "line_total": paise_to_str(line.line_total_paise)}
        for line in po.lines
    ]
    return header, rows + [dict(BLANK_ROW) for _ in range(EXTRA_ROWS)]
