import os
from datetime import timedelta

from dotenv import load_dotenv
from flask import Flask

from app.blueprints import register_blueprints

load_dotenv()


def create_app() -> Flask:
    app = Flask(__name__)

    secret = os.getenv("FLASK_SECRET_KEY")
    if not secret:
        raise RuntimeError("FLASK_SECRET_KEY must be set in .env")
    app.config.update(
        SECRET_KEY=secret,
        MAX_CONTENT_LENGTH=3 * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    )

    register_blueprints(app)
    return app