import logging
import os

from flask import Flask, render_template
from werkzeug.exceptions import HTTPException

from .models import db

log = logging.getLogger("po_tool")


def create_app(test_config=None):
    app = Flask(__name__)
    env = os.environ.get("APP_ENV", "production")
    secret = os.environ.get("SECRET_KEY")
    if not secret and env == "development":
        secret = "dev-only-not-a-secret"  # local runs only; production must set SECRET_KEY

    uri = os.environ.get("DATABASE_URL", "sqlite:///po_tool.db")
    for old in ("postgres://", "postgresql://"):  # hosts often give the old scheme
        if uri.startswith(old):
            uri = "postgresql+psycopg://" + uri[len(old):]

    app.config.update(
        SECRET_KEY=secret,
        SQLALCHEMY_DATABASE_URI=uri,
        SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True},
        MAX_CONTENT_LENGTH=6 * 1024 * 1024,  # a 5 MB PDF plus form overhead
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=env != "development",
        STORAGE_DIR=os.environ.get("STORAGE_DIR", "storage"),
        S3_BUCKET=os.environ.get("S3_BUCKET"),
    )
    if test_config:
        app.config.update(test_config)
    if not app.config["SECRET_KEY"]:
        raise RuntimeError("SECRET_KEY is not set. Set it in the environment (see .env.example).")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    db.init_app(app)
    with app.app_context():
        db.create_all()  # fine for this project; use Alembic migrations for a real change history

    from . import views

    app.register_blueprint(views.bp)

    @app.errorhandler(HTTPException)
    def http_error(err):
        return render_template("error.html", code=err.code, message=err.description), err.code

    @app.errorhandler(Exception)
    def server_error(err):
        log.exception("unhandled error: %s", err)
        message = "Something went wrong on our side. The error has been logged; please try again."
        return render_template("error.html", code=500, message=message), 500

    return app
