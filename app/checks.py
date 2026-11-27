"""The PO checks. Pure functions: the same code runs when the form is saved and again on submit."""
from .parser import fmt_inr

TOLERANCE_PAISE = 100  # ₹1, as the brief allows for rounding


def run_checks(header, lines):
    """Return (errors, notes).

    errors: {field_key: message}. Field keys are 'po_number', 'po_date', 'vendor_name', 'total',
            and 'line<row>.quantity' / '.unit_price' / '.line_total' for each line row.
    notes:  informational messages, such as 'Line items not checked'.
    """
    errors, notes = {}, []
    if not header.get("po_number"):
        errors["po_number"] = "PO number is missing."
    if not header.get("po_date"):
        errors["po_date"] = "PO date is missing or not a date (use DD-MM-YYYY)."
    if not header.get("vendor_name"):
        errors["vendor_name"] = "Vendor name is missing."
    total = header.get("total_paise")
    if total is None or total <= 0:
        errors["total"] = "PO total is missing or not a positive amount."

    if not lines:
        notes.append("Line items not checked.")

    line_sum, sums_complete = 0, True
    for line in lines:
        row = line["row"]
        qty, unit, amount = line["quantity"], line["unit_price_paise"], line["line_total_paise"]
        if qty is None or qty <= 0:
            errors[f"line{row}.quantity"] = "Quantity must be a positive whole number."
        if unit is None or unit <= 0:
            errors[f"line{row}.unit_price"] = "Unit price must be a positive amount."
        if amount is None:
            errors[f"line{row}.line_total"] = "Line total is missing or not an amount."
            sums_complete = False
        else:
            line_sum += amount
            if qty and qty > 0 and unit and unit > 0 and abs(qty * unit - amount) > TOLERANCE_PAISE:
                errors[f"line{row}.line_total"] = (
                    f"Quantity × unit price is {fmt_inr(qty * unit)}, not {fmt_inr(amount)}."
                )

    if lines and sums_complete and total and total > 0 and abs(line_sum - total) > TOLERANCE_PAISE:
        errors["total"] = (
            f"Line totals add up to {fmt_inr(line_sum)}, but the PO total is {fmt_inr(total)}."
        )
    return errors, notes
