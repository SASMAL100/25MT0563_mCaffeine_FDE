"""Create the four test users and a few sample POs. Safe to run more than once.

    SEED_PASSWORD='choose-a-long-password' python seed.py
"""
import os
import sys

from app import create_app, services
from app.auth import hash_password
from app.models import PO, User, db

USERS = {
    "creator1": "creator",
    "creator2": "creator",
    "approver1": "approver",
    "lead1": "creator,approver",
}
SAMPLES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples")


def main():
    password = os.environ.get("SEED_PASSWORD", "")
    if len(password) < 10:
        sys.exit("Set SEED_PASSWORD to at least 10 characters, then run again.")
    app = create_app()
    with app.app_context():
        for name, roles in USERS.items():
            if not User.query.filter_by(username=name).first():
                db.session.add(User(username=name, roles=roles, password_hash=hash_password(password)))
        db.session.commit()
        users = {u.username: u for u in User.query.all()}

        # (creator, sample file, submit it?)
        plan = [
            ("creator1", "sample_1_digital.pdf", True),
            ("creator1", "sample_4_garbled.pdf", False),
            ("creator2", "sample_2_mismatch.pdf", False),
        ]
        for creator, filename, submit in plan:
            if PO.query.filter_by(pdf_name=filename).first():
                continue
            with open(os.path.join(SAMPLES_DIR, filename), "rb") as handle:
                po, message = services.create_from_pdf(users[creator], handle.read(), filename)
            if po is None:
                print(f"skipped {filename}: {message}")
                continue
            if submit:
                services.submit(users[creator], po)
            print(f"{filename} -> PO {po.id} ({po.status}) {message or ''}")


if __name__ == "__main__":
    main()
