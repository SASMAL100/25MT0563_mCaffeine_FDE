import io
import os

import pytest

from app import create_app
from app.auth import hash_password
from app.models import PO, History, User, db

SAMPLES = os.path.join(os.path.dirname(__file__), "..", "samples")
PASSWORD = "correct-horse-1"
USERS = {"creator1": "creator", "creator2": "creator", "approver1": "approver", "lead1": "creator,approver"}


@pytest.fixture
def app(tmp_path):
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-secret",
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 't.db'}",
        "SESSION_COOKIE_SECURE": False,
        "STORAGE_DIR": str(tmp_path / "store"),
    })
    with app.app_context():
        hashed = hash_password(PASSWORD)
        for name, roles in USERS.items():
            db.session.add(User(username=name, roles=roles, password_hash=hashed))
        db.session.commit()
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


class Session:
    """A logged-in test client that sends the CSRF token the way a browser form would."""

    def __init__(self, app, username):
        self.client = app.test_client()
        self.client.post("/login", data={"username": username, "password": PASSWORD})
        with self.client.session_transaction() as sess:
            self.csrf = sess["csrf"]

    def post(self, url, data=None, **kw):
        data = dict(data or {}, csrf=self.csrf)
        return self.client.post(url, data=data, **kw)

    def get(self, url):
        return self.client.get(url)

    def upload(self, filename):
        with open(os.path.join(SAMPLES, filename), "rb") as handle:
            body = {"pdf": (io.BytesIO(handle.read()), filename)}
        return self.post("/pos/new", data=body, content_type="multipart/form-data")


def po_by_number(app, number):
    with app.app_context():
        po = PO.query.filter_by(po_number=number).first()
        return po.id, po.status


def test_unauthenticated_requests_get_401(app):
    client = app.test_client()
    assert client.get("/pos").status_code == 401
    assert client.post("/pos/1/approve").status_code == 401


def test_health_reports_database_up(app):
    assert app.test_client().get("/health").data == b"OK"


def test_bad_password_is_refused(app):
    client = app.test_client()
    assert client.post("/login", data={"username": "creator1", "password": "wrong"}).status_code == 401


def test_post_without_csrf_token_is_refused(app):
    creator = Session(app, "creator1")
    assert creator.client.post("/pos/new").status_code == 400


def test_digital_upload_creates_draft_with_lines(app):
    creator = Session(app, "creator1")
    resp = creator.upload("sample_1_digital.pdf")
    assert resp.status_code == 302
    with app.app_context():
        po = PO.query.filter_by(po_number="PO-2026-001").one()
        assert po.status == "DRAFT"
        assert po.extraction_method == "text_layer"
        assert len(po.lines) == 5
        assert po.total_paise == 25420000
        assert po.pdf_key


def test_mismatched_total_blocks_submit(app):
    creator = Session(app, "creator2")
    creator.upload("sample_2_mismatch.pdf")
    po_id, status = po_by_number(app, "PO-2026-003")
    resp = creator.post(f"/pos/{po_id}/submit")
    assert resp.status_code == 422
    assert status == "DRAFT"


def test_resent_duplicate_is_refused_without_revealing_owner(app):
    Session(app, "creator1").upload("sample_1_digital.pdf")
    resp = Session(app, "creator2").upload("sample_3_resent.pdf")
    assert resp.status_code == 409
    body = resp.get_data(as_text=True)
    assert "already exists" in body
    assert "creator1" not in body


def test_garbled_scan_creates_manual_draft(app):
    creator = Session(app, "creator1")
    resp = creator.upload("sample_4_garbled.pdf")
    assert resp.status_code == 302
    with app.app_context():
        po = PO.query.filter(PO.pdf_name == "sample_4_garbled.pdf").one()
        assert po.extraction_method == "manual"
        assert po.lines == []
        assert po.po_number is None


def test_creator_cannot_open_another_creators_po(app):
    Session(app, "creator1").upload("sample_1_digital.pdf")
    po_id, _ = po_by_number(app, "PO-2026-001")
    assert Session(app, "creator2").get(f"/pos/{po_id}").status_code == 404


def test_full_approval_flow_and_history(app):
    creator = Session(app, "creator1")
    creator.upload("sample_1_digital.pdf")
    po_id, _ = po_by_number(app, "PO-2026-001")

    assert creator.post(f"/pos/{po_id}/submit").status_code == 302
    assert creator.get(f"/pos/{po_id}/edit").status_code == 409  # locked once submitted
    assert creator.post(f"/pos/{po_id}/approve").status_code == 403  # creator is not an approver

    approver = Session(app, "approver1")
    assert approver.post(f"/pos/{po_id}/approve", data={"remark": "ok"}).status_code == 302
    assert approver.post(f"/pos/{po_id}/approve").status_code == 409  # second approve refused
    assert approver.post(f"/pos/{po_id}/reject", data={"remark": "late"}).status_code == 409

    with app.app_context():
        po = db.session.get(PO, po_id)
        assert po.status == "APPROVED"
        actions = [(h.action, h.actor.username) for h in History.query.filter_by(po_id=po_id).order_by(History.id)]
        assert actions == [("SUBMIT", "creator1"), ("APPROVE", "approver1")]


def test_nobody_can_approve_a_po_they_created(app):
    lead = Session(app, "lead1")
    lead.upload("sample_1_digital.pdf")
    po_id, _ = po_by_number(app, "PO-2026-001")
    lead.post(f"/pos/{po_id}/submit")
    assert lead.post(f"/pos/{po_id}/approve").status_code == 403
    assert Session(app, "approver1").post(f"/pos/{po_id}/approve").status_code == 302


def test_rejection_needs_reason(app):
    creator = Session(app, "creator1")
    creator.upload("sample_1_digital.pdf")
    po_id, _ = po_by_number(app, "PO-2026-001")
    creator.post(f"/pos/{po_id}/submit")

    approver = Session(app, "approver1")
    assert approver.post(f"/pos/{po_id}/reject", data={"remark": "   "}).status_code == 400
    assert approver.post(f"/pos/{po_id}/reject", data={"remark": "Wrong vendor"}).status_code == 302
    assert po_by_number(app, "PO-2026-001")[1] == "REJECTED"


def test_creator_edit_and_resubmit_after_rejection(app):
    creator = Session(app, "creator1")
    creator.upload("sample_1_digital.pdf")
    po_id, _ = po_by_number(app, "PO-2026-001")
    creator.post(f"/pos/{po_id}/submit")
    Session(app, "approver1").post(f"/pos/{po_id}/reject", data={"remark": "Check price"})

    fields = {"po_number": "PO-2026-001", "po_date": "15-11-2026", "vendor_name": "ABC Industries",
              "total": "2542000.00", "sku": ["MC-001"], "description": ["Body Wash"], "quantity": ["500"],
              "unit_price": ["120.00"], "line_total": ["60000.00"]}
    assert creator.post(f"/pos/{po_id}/edit", data=fields).status_code == 200  # saved; checks flag the rest
    assert creator.post(f"/pos/{po_id}/submit").status_code == 422

    fields["total"] = "60000.00"
    assert creator.post(f"/pos/{po_id}/edit", data=fields).status_code == 302
    assert creator.post(f"/pos/{po_id}/submit").status_code == 302
    with app.app_context():
        assert [h.action for h in History.query.filter_by(po_id=po_id).order_by(History.id)] == [
            "SUBMIT", "REJECT", "RESUBMIT"]


def test_duplicate_number_cannot_be_saved_on_edit(app):
    Session(app, "creator1").upload("sample_1_digital.pdf")
    creator2 = Session(app, "creator2")
    creator2.post("/pos/new", data={"po_number": "PO-2026-003", "po_date": "20-11-2026", "vendor_name": "X",
                                    "total": "10.00", "sku": ["A"], "description": ["a"], "quantity": ["1"],
                                    "unit_price": ["10.00"], "line_total": ["10.00"]})
    po_id, _ = po_by_number(app, "PO-2026-003")
    resp = creator2.post(f"/pos/{po_id}/edit", data={"po_number": "PO-2026-001", "po_date": "20-11-2026",
                                                     "vendor_name": "X", "total": "10.00"})
    assert resp.status_code == 409
    assert "already exists" in resp.get_data(as_text=True)


def test_approver_gets_404_for_a_draft_po(app):
    creator = Session(app, "creator2")
    creator.upload("sample_2_mismatch.pdf")
    po_id, status = po_by_number(app, "PO-2026-003")
    assert status == "DRAFT"
    approver = Session(app, "approver1")
    assert approver.post(f"/pos/{po_id}/approve").status_code == 404
    assert approver.post(f"/pos/{po_id}/reject", data={"remark": "no"}).status_code == 404


def test_failed_save_removes_stored_pdf(app, monkeypatch):
    from app import services

    creator = Session(app, "creator1")
    with app.app_context():
        storage = services.get_storage()
        stored = []
        put = storage.put
        storage.put = lambda data: stored.append(put(data)) or stored[-1]
        removed = []
        storage.delete = removed.append

        def broken(*args, **kw):
            raise RuntimeError("database down")

        monkeypatch.setattr(services, "create_draft", broken)
        with open(os.path.join(SAMPLES, "sample_1_digital.pdf"), "rb") as handle:
            data = handle.read()
        with pytest.raises(RuntimeError):
            services.create_from_pdf(User.query.filter_by(username="creator1").first(), data, "x.pdf")
        assert removed == stored and len(stored) == 1
