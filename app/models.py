from datetime import datetime, timezone

from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


def utcnow():
    return datetime.now(timezone.utc)


class User(db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False)
    password_hash = db.Column(db.String(100), nullable=False)
    roles = db.Column(db.String(64), nullable=False)  # "creator", "approver" or "creator,approver"

    def has_role(self, role):
        return role in self.roles.split(",")


class PO(db.Model):
    __tablename__ = "pos"
    id = db.Column(db.Integer, primary_key=True)
    # NULL is allowed for drafts that have no number yet; a set number must be unique.
    po_number = db.Column(db.String(64), unique=True, nullable=True)
    po_date = db.Column(db.Date, nullable=True)
    vendor_name = db.Column(db.String(200), nullable=True)
    total_paise = db.Column(db.BigInteger, nullable=True)  # money is integer paise, never float
    status = db.Column(db.String(16), nullable=False, default="DRAFT", index=True)
    extraction_method = db.Column(db.String(16), nullable=False, default="manual")  # text_layer | manual
    creator_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    pdf_key = db.Column(db.String(255), nullable=True)  # key in object storage, never a user-chosen path
    pdf_name = db.Column(db.String(255), nullable=True)  # original file name, for display only
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    creator = db.relationship("User")
    lines = db.relationship(
        "POLine", back_populates="po", cascade="all, delete-orphan", order_by="POLine.position"
    )
    history = db.relationship("History", order_by="History.id", viewonly=True)


class POLine(db.Model):
    __tablename__ = "po_lines"
    id = db.Column(db.Integer, primary_key=True)
    po_id = db.Column(db.Integer, db.ForeignKey("pos.id"), nullable=False, index=True)
    position = db.Column(db.Integer, nullable=False)
    sku = db.Column(db.String(32), nullable=True)
    description = db.Column(db.String(300), nullable=True)
    quantity = db.Column(db.Integer, nullable=True)
    unit_price_paise = db.Column(db.BigInteger, nullable=True)
    line_total_paise = db.Column(db.BigInteger, nullable=True)

    po = db.relationship("PO", back_populates="lines")


class History(db.Model):
    """Append-only action log. The app only ever inserts rows here; nothing edits or deletes them."""

    __tablename__ = "history"
    id = db.Column(db.Integer, primary_key=True)
    po_id = db.Column(db.Integer, db.ForeignKey("pos.id"), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    action = db.Column(db.String(16), nullable=False)  # SUBMIT | RESUBMIT | APPROVE | REJECT
    from_status = db.Column(db.String(16), nullable=False)
    to_status = db.Column(db.String(16), nullable=False)
    remark = db.Column(db.Text, nullable=True)
    at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    actor = db.relationship("User")
