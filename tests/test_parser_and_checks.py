import os
from datetime import date

from app.checks import run_checks
from app.parser import extract_po, looks_readable, parse_date, parse_money, parse_qty, pdf_text

SAMPLES = os.path.join(os.path.dirname(__file__), "..", "samples")


def read_sample(name):
    with open(os.path.join(SAMPLES, name), "rb") as handle:
        return extract_po(pdf_text(handle.read()))


def test_money_variants_match():
    expected = 12450000  # ₹1,24,500.00 in paise
    for raw in ["₹1,24,500.00", "Rs. 124500", "INR 1,24,500", "124,500", "124500.00", "INR 1,24,500.00"]:
        assert parse_money(raw) == expected, raw


def test_money_rejects_garbage_and_sub_paisa():
    assert parse_money("12,3x0") is None
    assert parse_money("1.005") is None
    assert parse_money(None) is None


def test_quantity_and_dates():
    assert parse_qty("1,500") == 1500
    assert parse_qty("12.5") is None
    for raw in ["15-11-2026", "15/11/2026", "15.11.2026", "15 Nov 2026"]:
        assert parse_date(raw) == date(2026, 11, 15), raw  # day first
    assert parse_date("not a date") is None


def test_clean_digital_po_is_read_fully():
    info = read_sample("sample_1_digital.pdf")
    header, lines = info["header"], info["lines"]
    assert info["readable"] is True
    assert header["po_number"] == "PO-2026-001"
    assert header["po_date"] == date(2026, 11, 15)
    assert header["vendor_name"] == "ABC Industries"
    assert header["total_paise"] == 25420000
    assert len(lines) == 5
    assert lines[3]["description"] == "Coffee Body Scrub with Arabica Extract and Walnut Shell 250g"
    errors, notes = run_checks(header, lines)
    assert errors == {} and notes == []


def test_mismatch_sample_fails_the_po_maths_check():
    info = read_sample("sample_2_mismatch.pdf")
    errors, _ = run_checks(info["header"], info["lines"])
    assert info["header"]["total_paise"] == 14250000
    assert "total" in errors and "add up" in errors["total"]


def test_garbled_sample_is_refused_as_unreadable():
    info = read_sample("sample_4_garbled.pdf")
    assert info["readable"] is False
    assert info["lines"] == []
    assert looks_readable("PURCHASE ORDER\nPO Number : PO-1\n") is True
    assert looks_readable("×¸÷ ¿«°×¦¶ U«¿¦®¸÷¿°§¯ ×C±¿§¨°¤¤¦") is False


def test_line_maths_tolerance_is_one_rupee():
    base = {"po_number": "X", "po_date": date(2026, 1, 1), "vendor_name": "V", "total_paise": 60000}
    ok = [{"row": 0, "quantity": 500, "unit_price_paise": 120, "line_total_paise": 60000}]
    close = [{"row": 0, "quantity": 500, "unit_price_paise": 120, "line_total_paise": 60099}]
    off = [{"row": 0, "quantity": 500, "unit_price_paise": 120, "line_total_paise": 60200}]
    assert run_checks(base, ok)[0] == {}
    assert run_checks(base, close)[0] == {}
    assert "line0.line_total" in run_checks(base, off)[0]


def test_no_lines_is_reported_not_passed_silently():
    header = {"po_number": "X", "po_date": date(2026, 1, 1), "vendor_name": "V", "total_paise": 100}
    errors, notes = run_checks(header, [])
    assert errors == {}
    assert notes == ["Line items not checked."]
