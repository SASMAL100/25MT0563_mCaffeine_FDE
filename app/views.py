"""Routes. Each route checks login and role, then hands the work to services.py."""
import logging
import secrets
from functools import wraps

from flask import (Blueprint, Response, abort, flash, g, redirect, render_template, request, session, url_for)
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from . import services
from .auth import DUMMY_HASH, check_password
from .forms import posted_to_form, po_to_form, read_form
from .models import PO, User, db
from .parser import fmt_date, fmt_inr
from .storage import get_storage

log = logging.getLogger("po_tool")
bp = Blueprint("web", __name__)


# ---------- request plumbing ---------------------------------------------------

@bp.app_context_processor
def template_helpers():
    return {"csrf_token": _csrf_token, "fmt_inr": fmt_inr, "fmt_date": fmt_date}


def _csrf_token():
    if not session.get("csrf"):
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


@bp.before_app_request
def csrf_guard():
    # Only logged-in sessions need the token: without a session there is nothing to forge,
    # and unauthenticated requests should get a clean 401 from login_required.
    if request.method == "POST" and session.get("uid"):
        expected = (session.get("csrf") or "").encode()
        given = (request.form.get("csrf") or "").encode()
        if not expected or not secrets.compare_digest(given, expected):
            abort(400, "Your form has expired. Go back, refresh the page and try again.")


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        user = db.session.get(User, session["uid"]) if session.get("uid") else None
        if user is None:
            return render_template("login.html", error="Please log in first."), 401
        g.user = user
        return view(*args, **kwargs)

    return wrapper


def require_role(role):
    if not g.user.has_role(role):
        abort(403, f"Only users with the {role} role can do this.")


def _detail_context(po, errors=None, notes=None):
    if errors is None:
        errors, notes = services.check_po(po)
    is_creator = po.creator_id == g.user.id
    return dict(
        po=po,
        errors=errors,
        notes=notes or [],
        can_edit=is_creator and po.status in services.EDITABLE,
        can_submit=is_creator and po.status in services.EDITABLE,
        can_decide=g.user.has_role("approver") and not is_creator and po.status == "SUBMITTED",
    )


# ---------- health and login --------------------------------------------------

@bp.get("/health")
def health():
    try:
        db.session.execute(text("SELECT 1"))
        return "OK", 200
    except SQLAlchemyError:
        log.exception("health check: database unreachable")
        return "DATABASE UNREACHABLE", 503


@bp.get("/login")
def login_form():
    return render_template("login.html", error=None)


@bp.post("/login")
def login():
    username = (request.form.get("username") or "").strip().lower()
    password = request.form.get("password") or ""
    user = User.query.filter_by(username=username).first()
    good = check_password(user.password_hash if user else DUMMY_HASH, password)
    if user is None or not good:
        log.info("failed login for username=%r", username)
        return render_template("login.html", error="Wrong username or password."), 401
    session.clear()
    session["uid"] = user.id
    session["csrf"] = secrets.token_urlsafe(32)
    return redirect(url_for("web.list_pos"))


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("web.login_form"))


@bp.get("/")
def index():
    return redirect(url_for("web.list_pos"))


# ---------- purchase orders ----------------------------------------------------

@bp.get("/pos")
@login_required
def list_pos():
    return render_template("list.html", pos=services.list_for(g.user))


@bp.get("/pos/new")
@login_required
def new_form():
    require_role("creator")
    header, rows = posted_to_form(request.form)
    return render_template("form.html", po=None, header=header, rows=rows, errors={}, notes=[])


@bp.post("/pos/new")
@login_required
def new_submit():
    require_role("creator")
    upload = request.files.get("pdf")
    if upload and upload.filename:
        po, message = services.create_from_pdf(g.user, upload.read(), upload.filename)
        if po is None:
            flash(message, "error")
            header, rows = posted_to_form(request.form)
            status = 409 if message == services.DUPLICATE_MSG else 422
            return render_template("form.html", po=None, header=header, rows=rows, errors={}, notes=[]), status
        flash(message or "PDF read. Check the highlighted fields, then submit.", "warn" if message else "ok")
        return redirect(url_for("web.edit_form", po_id=po.id))

    header, lines = read_form(request.form)
    errors, notes, duplicate = services.check_values(header, lines)
    if duplicate:
        header_strings, rows = posted_to_form(request.form)
        return render_template("form.html", po=None, header=header_strings, rows=rows,
                               errors=errors, notes=notes), 409
    po = services.create_draft(g.user, header, lines)
    flash("Draft created.", "ok")
    return redirect(url_for("web.edit_form", po_id=po.id))


@bp.get("/pos/<int:po_id>")
@login_required
def detail(po_id):
    po = services.load_visible(g.user, po_id)
    return render_template("detail.html", **_detail_context(po))


@bp.get("/pos/<int:po_id>/edit")
@login_required
def edit_form(po_id):
    po = services.load_visible(g.user, po_id)
    if po.creator_id != g.user.id:
        abort(403, "Only the creator can edit this PO.")
    if po.status not in services.EDITABLE:
        abort(409, "This PO is locked while it is submitted or approved.")
    errors, notes = services.check_po(po)
    header, rows = po_to_form(po)
    return render_template("form.html", po=po, header=header, rows=rows, errors=errors, notes=notes)


@bp.post("/pos/<int:po_id>/edit")
@login_required
def edit_submit(po_id):
    po = services.load_visible(g.user, po_id)
    header, lines = read_form(request.form)
    errors, notes, saved = services.save_draft(g.user, po, header, lines)
    if not saved:
        header_strings, rows = posted_to_form(request.form)
        return render_template("form.html", po=po, header=header_strings, rows=rows, errors=errors,
                               notes=notes), 409
    if errors:
        flash("Saved as a draft. Fix the highlighted fields before you submit.", "warn")
        header_strings, rows = po_to_form(po)
        return render_template("form.html", po=po, header=header_strings, rows=rows, errors=errors, notes=notes)
    flash("Saved.", "ok")
    return redirect(url_for("web.detail", po_id=po.id))


@bp.post("/pos/<int:po_id>/submit")
@login_required
def submit(po_id):
    po = services.load_visible(g.user, po_id)
    ok, errors, notes = services.submit(g.user, po)
    if not ok:
        flash("Not submitted. Fix the problems listed below first.", "error")
        return render_template("detail.html", **_detail_context(po, errors, notes)), 422
    flash("Submitted for approval.", "ok")
    return redirect(url_for("web.detail", po_id=po.id))


@bp.post("/pos/<int:po_id>/approve")
@login_required
def approve(po_id):
    require_role("approver")
    po = services.load_visible(g.user, po_id)  # DRAFT POs are hidden from approvers: 404
    services.decide(g.user, po, "APPROVED", request.form.get("remark"))
    flash("Approved.", "ok")
    return redirect(url_for("web.detail", po_id=po.id))


@bp.post("/pos/<int:po_id>/reject")
@login_required
def reject(po_id):
    require_role("approver")
    po = services.load_visible(g.user, po_id)  # DRAFT POs are hidden from approvers: 404
    services.decide(g.user, po, "REJECTED", request.form.get("remark"))
    flash("Rejected. The creator can fix it and resubmit.", "ok")
    return redirect(url_for("web.detail", po_id=po.id))


@bp.get("/pos/<int:po_id>/pdf")
@login_required
def pdf(po_id):
    po = services.load_visible(g.user, po_id)
    if not po.pdf_key:
        abort(404)
    data = get_storage().get(po.pdf_key)
    response = Response(data, mimetype="application/pdf")
    response.headers["Content-Disposition"] = f'inline; filename="{po.pdf_name or "po.pdf"}"'
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "private, no-store"
    return response
