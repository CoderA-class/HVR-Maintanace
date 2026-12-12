import os
import math
import hashlib
import json
import logging
import sys
from collections import defaultdict, deque
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

from flask import Flask, Response, jsonify, make_response, render_template, request, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

from app.blueprints import register_blueprints
from app.db import DB_ERROR_TYPES, _env_bool, database_backend, query_one
from app.env import load_dotenv
from app.i18n import translate
from app.periods import format_sast

load_dotenv()

_PLACEHOLDER_SECRET = "replace-with-a-long-random-secret"
CSS_BREAKPOINT_NORMALIZATION = (
    ("max-width: 1000px", "max-width: 900px"),
    ("max-width: 920px", "max-width: 900px"),
    ("max-width: 650px", "max-width: 700px"),
    ("max-width: 560px", "max-width: 600px"),
    ("max-width: 480px", "max-width: 520px"),
)


class StructuredLogFormatter(logging.Formatter):
    def format(self, record):
        message = record.getMessage()
        for name in (
            "FLASK_SECRET_KEY",
            "ADMIN_BOOTSTRAP_TOKEN",
            "SUPABASE_DB_URL",
            "SUPABASE_SERVICE_ROLE_KEY",
            "MSSQL_PASSWORD",
        ):
            secret = os.getenv(name, "")
            if secret:
                message = message.replace(secret, "[REDACTED]")
        return json.dumps(
            {
                "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
                "level": record.levelname,
                "logger": record.name,
                "message": message,
                "error_type": record.exc_info[0].__name__ if record.exc_info else None,
            },
            ensure_ascii=False,
        )


def create_app() -> Flask:
    app = Flask(__name__, static_folder="../public/static", static_url_path="/static")

    secret = os.getenv("FLASK_SECRET_KEY", "").strip()
    if not secret or secret == _PLACEHOLDER_SECRET:
        raise RuntimeError("FLASK_SECRET_KEY must be set to a unique secret in .env")
    backend = database_backend()
    if backend == "supabase" and not os.getenv("SUPABASE_DB_URL", "").strip():
        raise RuntimeError("SUPABASE_DB_URL must be set when DATABASE_BACKEND=supabase")
    session_secure = _env_bool("SESSION_COOKIE_SECURE", False)
    app_env = os.getenv("APP_ENV", "development").strip().lower()
    supabase_url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    supabase_anon_key = os.getenv("SUPABASE_ANON_KEY", "").strip()
    storage_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if app_env == "production":
        base_url = os.getenv("APP_BASE_URL", "").strip()
        try:
            parsed_base_url = urlsplit(base_url)
            parsed_base_url.port
        except ValueError as exc:
            raise RuntimeError("APP_BASE_URL must be a valid HTTPS URL in production") from exc
        if not session_secure:
            raise RuntimeError("SESSION_COOKIE_SECURE must be true in production")
        if (
            parsed_base_url.scheme.lower() != "https"
            or not parsed_base_url.hostname
            or parsed_base_url.username
            or parsed_base_url.password
        ):
            raise RuntimeError("APP_BASE_URL must be a valid HTTPS URL in production")
        if not supabase_url or not supabase_anon_key or not storage_key:
            raise RuntimeError(
                "SUPABASE_URL, SUPABASE_ANON_KEY, and SUPABASE_SERVICE_ROLE_KEY "
                "must be set for production storage."
            )
        try:
            parsed_supabase_url = urlsplit(supabase_url)
            parsed_supabase_url.port
        except ValueError as exc:
            raise RuntimeError("SUPABASE_URL must be a valid HTTPS URL in production") from exc
        if (
            parsed_supabase_url.scheme.lower() != "https"
            or not parsed_supabase_url.hostname
            or parsed_supabase_url.username
            or parsed_supabase_url.password
        ):
            raise RuntimeError("SUPABASE_URL must be a valid HTTPS URL in production")
    try:
        storage_timeout = int(os.getenv("SUPABASE_STORAGE_TIMEOUT", "20"))
    except ValueError as exc:
        raise RuntimeError("SUPABASE_STORAGE_TIMEOUT must be a positive integer.") from exc
    if storage_timeout <= 0:
        raise RuntimeError("SUPABASE_STORAGE_TIMEOUT must be a positive integer.")
    app.config.update(
        SECRET_KEY=secret,
        APP_VERSION=os.getenv("APP_VERSION", "1.0.0"),
        ADMIN_BOOTSTRAP_TOKEN=os.getenv("ADMIN_BOOTSTRAP_TOKEN", "").strip(),
        MAX_CONTENT_LENGTH=(4 * 1024 * 1024 if os.getenv("VERCEL") == "1" else 24 * 1024 * 1024),
        DATABASE_BACKEND=backend,
        APP_ENV=app_env,
        SUPABASE_URL=supabase_url,
        SUPABASE_ANON_KEY=supabase_anon_key,
        SUPABASE_SERVICE_ROLE_KEY=storage_key,
        SUPABASE_STORAGE_TIMEOUT=storage_timeout,
        SUPABASE_CHECK_IMAGES_BUCKET=os.getenv(
            "SUPABASE_CHECK_IMAGES_BUCKET", "check-images"
        ).strip(),
        SUPABASE_FLOORPLANS_BUCKET=os.getenv("SUPABASE_FLOORPLANS_BUCKET", "floorplans").strip(),
        LOG_LEVEL=os.getenv("LOG_LEVEL", "INFO").upper(),
        PORT=int(os.getenv("PORT", "5222")),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=session_secure,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    )
    if _env_bool("BEHIND_PROXY", False):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    if app_env == "production":
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(StructuredLogFormatter())
        app.logger.handlers.clear()
        app.logger.addHandler(handler)
        app.logger.setLevel(app.config["LOG_LEVEL"])
        app.logger.propagate = False

    rate_buckets = defaultdict(deque)
    rate_lock = Lock()
    rate_rules = {
        "auth.login": (60, 300),
        "auth.setup_admin": (5, 3600),
        "rooms.scan_qr": (12, 300),
        "rooms.lookup_room": (40, 60),
        "checks.create_check_image_upload_url": (40, 300),
    }

    @app.before_request
    def _limit_sensitive_requests():
        rule = rate_rules.get(request.endpoint)
        bucket_name = request.endpoint
        if request.method == "POST" and request.mimetype == "multipart/form-data":
            rule = (20, 3600)
            bucket_name = "uploads"
        elif request.method != "POST":
            return None
        if rule is None:
            return None

        limit, window = rule
        now = monotonic()
        remote_addr = request.remote_addr or "unknown"
        buckets = [((bucket_name, remote_addr), limit, window)]
        if request.endpoint == "auth.login":
            username = request.form.get("username", "").strip().casefold()
            account_hash = hashlib.sha256(username.encode("utf-8")).hexdigest()
            buckets.append((("auth.login.account", remote_addr, account_hash), 10, 300))

        with rate_lock:
            for key, bucket_limit, bucket_window in buckets:
                history = rate_buckets[key]
                while history and history[0] <= now - bucket_window:
                    history.popleft()
                if len(history) >= bucket_limit:
                    retry_after = max(1, math.ceil(bucket_window - (now - history[0])))
                    response = make_response(
                        jsonify(error="Too many requests. Wait a moment and try again.")
                        if request.is_json or request.headers.get("Sec-Fetch-Mode") == "cors"
                        else render_template(
                            "error.html",
                            code=429,
                            title="Please wait before trying again",
                            text="Too many requests were received. Wait a moment, then try again.",
                        ),
                        429,
                    )
                    response.headers["Retry-After"] = str(retry_after)
                    return response
            for key, _, _ in buckets:
                rate_buckets[key].append(now)
            if len(rate_buckets) > 5000:
                for bucket, entries in list(rate_buckets.items()):
                    while entries and entries[0] <= now - 3600:
                        entries.popleft()
                    if entries:
                        continue
                    rate_buckets.pop(bucket, None)
                while len(rate_buckets) > 5000:
                    oldest = min(rate_buckets, key=lambda bucket: rate_buckets[bucket][0])
                    rate_buckets.pop(oldest, None)
        return None

    @app.get("/livez")
    def livez():
        return jsonify(status="ok"), 200

    @app.get("/readyz")
    @app.get("/healthz")
    def readiness():
        try:
            query_one("SELECT 1 AS ok")
        except DB_ERROR_TYPES:
            app.logger.exception("healthz database check failed")
            return jsonify(status="error"), 503
        return jsonify(status="ok"), 200

    @lru_cache(maxsize=256)
    def static_asset(filename: str) -> str:
        if filename == "css/app.bundle.css":
            _, digest = css_bundle_data()
            return url_for("css_bundle", v=digest)
        root = Path(app.static_folder).resolve()
        path = (root / filename).resolve()
        if root not in path.parents or not path.is_file():
            raise ValueError("Unknown static asset")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        return url_for("static", filename=filename, v=digest)

    @lru_cache(maxsize=1)
    def css_bundle_data() -> tuple[str, str]:
        css_root = Path(app.static_folder) / "css"
        sources = (
            "design-system.css",
            "app.css",
            "dashboard.css",
            "mobile.css",
            "mobile-app.css",
        )
        content = "\n".join(
            f"/* {filename} */\n{(css_root / filename).read_text(encoding='utf-8')}"
            for filename in sources
        )
        for old_breakpoint, canonical_breakpoint in CSS_BREAKPOINT_NORMALIZATION:
            content = content.replace(old_breakpoint, canonical_breakpoint)
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]
        return content, digest

    @app.get("/assets/app.bundle.css")
    def css_bundle():
        content, _ = css_bundle_data()
        response = Response(content, mimetype="text/css")
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response

    app.jinja_env.globals["static_asset"] = static_asset
    app.jinja_env.globals["_"] = translate
    app.jinja_env.filters["sast"] = format_sast

    @app.get("/service-worker.js")
    def service_worker():
        source = (Path(app.static_folder).parent / "service-worker.js").read_text(encoding="utf-8")
        response = Response(source, mimetype="application/javascript")
        response.headers["Service-Worker-Allowed"] = "/"
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.after_request
    def _security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; base-uri 'self'; object-src 'none'; script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https://*.supabase.co; "
            "media-src 'self' blob:; font-src 'self' data:; "
            "connect-src 'self' https://*.supabase.co; form-action 'self'; frame-ancestors 'self'",
        )
        if request.is_secure:
            response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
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
