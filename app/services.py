"""Business rules: who may see, edit, submit, approve or reject a PO, and what gets recorded.

Every rule is enforced here on the server. The templates only hide buttons for convenience.
"""
import logging
import os
import re
from datetime import datetime, timezone

from flask import abort
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError

from .checks import run_checks
from .models import PO, History, POLine, db
from .parser import extract_po, pdf_text
from .storage import get_storage

log = logging.getLogger("po_tool")

PDF_MAX_BYTES = 5 * 1024 * 1024
EDITABLE = ("DRAFT", "REJECTED")
DUPLICATE_MSG = "This PO number already exists."


def now():
    return datetime.now(timezone.utc)


# ---------- visibility -------------------------------------------------------

def visible_to(user, po):
    """Creators see their own POs. Approvers see every SUBMITTED PO and any PO they have decided."""
    if po.creator_id == user.id:
        return True
    if not user.has_role("approver"):
        return False
    if po.status == "SUBMITTED":
        return True
    return db.session.query(History.id).filter_by(po_id=po.id, actor_id=user.id).first() is not None


def load_visible(user, po_id):
    """Other people's POs return 404, so their existence is not revealed."""
    po = db.session.get(PO, po_id)
    if po is None or not visible_to(user, po):
        abort(404)
    return po


def list_for(user):
    query = PO.query.order_by(PO.updated_at.desc())
    if user.has_role("approver"):
        decided = select(History.po_id).where(History.actor_id == user.id)
        return query.filter(or_(PO.creator_id == user.id, PO.status == "SUBMITTED", PO.id.in_(decided))).all()
    return query.filter(PO.creator_id == user.id).all()


# ---------- values, checks ---------------------------------------------------

def po_header(po):
    return {"po_number": po.po_number, "po_date": po.po_date, "vendor_name": po.vendor_name,
            "total_paise": po.total_paise}


def po_lines(po):
    return [{"row": line.position, "sku": line.sku, "description": line.description,
             "quantity": line.quantity, "unit_price_paise": line.unit_price_paise,
             "line_total_paise": line.line_total_paise} for line in po.lines]


def check_values(header, lines, exclude_id=None):
    """Run every check, including the duplicate-number check. Returns (errors, notes, duplicate?)."""
    errors, notes = run_checks(header, lines)
    duplicate = False
    if header.get("po_number"):
        duplicate = db.session.query(PO.id).filter(
            PO.po_number == header["po_number"], PO.id != (exclude_id or 0)
        ).first() is not None
    if duplicate:
        errors["po_number"] = DUPLICATE_MSG
    return errors, notes, duplicate


def check_po(po):
    errors, notes, _ = check_values(po_header(po), po_lines(po), po.id)
    return errors, notes


# ---------- writes -----------------------------------------------------------

def _set_values(po, header, lines):
    po.po_number = header["po_number"]
    po.po_date = header["po_date"]
    po.vendor_name = header["vendor_name"]
    po.total_paise = header["total_paise"]
    po.lines = [
        POLine(position=i, sku=ln["sku"], description=ln["description"], quantity=ln["quantity"],
               unit_price_paise=ln["unit_price_paise"], line_total_paise=ln["line_total_paise"])
        for i, ln in enumerate(lines)
    ]


def _commit():
    try:
        db.session.commit()
    except IntegrityError:  # the database's unique constraint caught a race
        db.session.rollback()
        abort(409, DUPLICATE_MSG)


def _require_editable(user, po):
    if po.creator_id != user.id:
        abort(403, "Only the creator can edit this PO.")
    if po.status not in EDITABLE:
        abort(409, "This PO is locked while it is submitted or approved.")


def create_draft(user, header, lines, method="manual", pdf=None):
    po = PO(creator=user, status="DRAFT", extraction_method=method)
    _set_values(po, header, lines)
    if pdf:
        po.pdf_key, po.pdf_name = pdf
    db.session.add(po)
    _commit()
    return po


def save_draft(user, po, header, lines):
    """Save even when checks fail (it is still a draft). Refuse only a duplicate number.
    Returns (errors, notes, saved)."""
    _require_editable(user, po)
    errors, notes, duplicate = check_values(header, lines, po.id)
    if duplicate:
        return errors, notes, False
    _set_values(po, header, lines)
    po.updated_at = now()
    _commit()
    return errors, notes, True


def create_from_pdf(user, data, filename):
    """Returns (po, message). po is None when the upload is refused. message is a note for the user."""
    if len(data) > PDF_MAX_BYTES:
        return None, "That PDF is larger than 5 MB."
    if not data.startswith(b"%PDF-"):
        return None, "That file is not a PDF."
    try:
        info = extract_po(pdf_text(data))
    except Exception:
        log.exception("could not open uploaded PDF %s", filename)
        return None, "This PDF could not be opened. Fill in the details by hand."

    header, lines = info["header"], info["lines"]
    if header["po_number"] and db.session.query(PO.id).filter(PO.po_number == header["po_number"]).first():
        return None, DUPLICATE_MSG  # the message does not say whose PO it is

    storage = get_storage()
    key = storage.put(data)
    method = "text_layer" if info["readable"] else "manual"
    try:
        po = create_draft(user, header, lines, method=method, pdf=(key, _safe_name(filename)))
    except Exception:  # the row was not saved, so remove the PDF we just stored
        storage.delete(key)
        raise
    return po, info["message"]


def _safe_name(name):
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", os.path.basename(name or ""))[:200]
    return base or "po.pdf"


def _transition(po, actor, frm, to, action, remark=None):
    """Conditional UPDATE: only one of two simultaneous clicks can move the status."""
    result = db.session.execute(
        update(PO).where(PO.id == po.id, PO.status == frm).values(status=to, updated_at=now())
    )
    if result.rowcount != 1:
        db.session.rollback()
        abort(409, "This PO changed while you were looking at it. Refresh and try again.")
    db.session.add(History(po_id=po.id, actor_id=actor.id, action=action, from_status=frm,
                           to_status=to, remark=remark, at=now()))
    db.session.commit()


def submit(user, po):
    """Returns (ok, errors, notes). Checks run on the stored values, not on what the browser sent."""
    if po.creator_id != user.id:
        abort(403, "Only the creator can submit this PO.")
    if po.status not in EDITABLE:
        abort(409, "This PO has already been submitted.")
    errors, notes = check_po(po)
    if errors:
        return False, errors, notes
    action = "RESUBMIT" if po.status == "REJECTED" else "SUBMIT"
    _transition(po, user, po.status, "SUBMITTED", action)
    return True, {}, notes


def decide(user, po, to, remark):
    """Approve or reject. The caller has already checked the approver role."""
    if po.creator_id == user.id:
        abort(403, "You cannot approve or reject a PO you created.")
    if po.status != "SUBMITTED":
        abort(409, "Only a submitted PO can be approved or rejected.")
    remark = (remark or "").strip()
    if to == "REJECTED" and not remark:
        abort(400, "A rejection needs a reason.")
    action = "APPROVE" if to == "APPROVED" else "REJECT"
    _transition(po, user, "SUBMITTED", to, action, remark or None)
