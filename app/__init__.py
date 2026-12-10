import os
from datetime import timedelta

from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_from_directory
from werkzeug.middleware.proxy_fix import ProxyFix

from app.blueprints import register_blueprints
from app.db import DB_ERROR_TYPES, _env_bool, database_backend, query_one

load_dotenv()

_PLACEHOLDER_SECRET = "replace-with-a-long-random-secret"


def create_app() -> Flask:
    app = Flask(__name__)

    secret = os.getenv("FLASK_SECRET_KEY", "").strip()
    if not secret or secret == _PLACEHOLDER_SECRET:
        raise RuntimeError("FLASK_SECRET_KEY must be set to a unique secret in .env")
    backend = database_backend()
    if backend == "supabase" and not os.getenv("SUPABASE_DB_URL", "").strip():
        raise RuntimeError("SUPABASE_DB_URL must be set when DATABASE_BACKEND=supabase")
    session_secure = _env_bool("SESSION_COOKIE_SECURE", False)
    app.config.update(
        SECRET_KEY=secret,
        APP_VERSION=os.getenv("APP_VERSION", "1.0.0"),
        MAX_CONTENT_LENGTH=16 * 1024 * 1024,
        DATABASE_BACKEND=backend,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=session_secure,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    )
    if _env_bool("BEHIND_PROXY", False):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    @app.get("/healthz")
    def healthz():
        try:
            query_one("SELECT 1 AS ok")
        except DB_ERROR_TYPES:
            app.logger.exception("healthz database check failed")
            return jsonify(status="error"), 503
        return jsonify(status="ok"), 200

    @app.get("/service-worker.js")
    def service_worker():
        response = send_from_directory(
            app.static_folder, "service-worker.js", mimetype="application/javascript"
        )
        response.headers["Service-Worker-Allowed"] = "/"
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.after_request
    def _security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(self), microphone=(), geolocation=()"
        )
        if session_secure:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        if not request.path.startswith("/static/") and request.path != "/service-worker.js":
            response.headers.setdefault("Cache-Control", "private, no-store")
        return response

    register_blueprints(app)
    return app