import os
import math
import hashlib
import json
import logging
from collections import defaultdict, deque
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from logging.handlers import RotatingFileHandler
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, make_response, render_template, request, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

from app.blueprints import register_blueprints
from app.db import DB_ERROR_TYPES, _env_bool, database_backend, query_one

load_dotenv()

_PLACEHOLDER_SECRET = "replace-with-a-long-random-secret"


class StructuredLogFormatter(logging.Formatter):
    def format(self, record):
        message = record.getMessage()
        for name in ("FLASK_SECRET_KEY", "SUPABASE_DB_URL", "MSSQL_PASSWORD"):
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
    app = Flask(__name__)

    secret = os.getenv("FLASK_SECRET_KEY", "").strip()
    if not secret or secret == _PLACEHOLDER_SECRET:
        raise RuntimeError("FLASK_SECRET_KEY must be set to a unique secret in .env")
    backend = database_backend()
    if backend == "supabase" and not os.getenv("SUPABASE_DB_URL", "").strip():
        raise RuntimeError("SUPABASE_DB_URL must be set when DATABASE_BACKEND=supabase")
    session_secure = _env_bool("SESSION_COOKIE_SECURE", False)
    app_env = os.getenv("APP_ENV", "development").strip().lower()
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
    app.config.update(
        SECRET_KEY=secret,
        APP_VERSION=os.getenv("APP_VERSION", "1.0.0"),
        MAX_CONTENT_LENGTH=24 * 1024 * 1024,
        DATABASE_BACKEND=backend,
        APP_ENV=app_env,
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
        log_dir = Path(app.instance_path) / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            log_dir / "app.log", maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
        handler.setFormatter(StructuredLogFormatter())
        app.logger.handlers.clear()
        app.logger.addHandler(handler)
        app.logger.setLevel(app.config["LOG_LEVEL"])
        app.logger.propagate = False

    rate_buckets = defaultdict(deque)
    rate_lock = Lock()
    rate_rules = {
        "auth.login": (10, 300),
        "rooms.scan_qr": (12, 300),
        "rooms.lookup_room": (40, 60),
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
        key = (bucket_name, request.remote_addr or "unknown")
        with rate_lock:
            history = rate_buckets[key]
            while history and history[0] <= now - window:
                history.popleft()
            if len(history) >= limit:
                retry_after = max(1, math.ceil(window - (now - history[0])))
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
            history.append(now)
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
        root = Path(app.static_folder).resolve()
        path = (root / filename).resolve()
        if root not in path.parents or not path.is_file():
            raise ValueError("Unknown static asset")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        return url_for("static", filename=filename, v=digest)

    app.jinja_env.globals["static_asset"] = static_asset

    @app.get("/service-worker.js")
    def service_worker():
        asset_paths = sorted(
            path.relative_to(app.static_folder).as_posix()
            for path in Path(app.static_folder).rglob("*")
            if path.is_file() and path.name != "service-worker.js"
        )
        asset_urls = [static_asset(path) for path in asset_paths]
        asset_urls.extend(
            url_for("static", filename=path)
            for path in ("offline.html", "css/offline.css", "JS/offline-page.js")
        )
        asset_manifest = json.dumps(asset_urls)
        cache_version = hashlib.sha256(asset_manifest.encode("utf-8")).hexdigest()[:16]
        source = (Path(app.static_folder) / "service-worker.js").read_text(encoding="utf-8")
        source = source.replace(
            "__OFFLINE_STORE_URL__", json.dumps(static_asset("JS/offline-store.js"))
        )
        source = source.replace("__CACHED_ASSETS__", asset_manifest)
        source = source.replace("__CACHE_VERSION__", cache_version)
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
            "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; "
            "font-src 'self' data:; connect-src 'self'; form-action 'self'; frame-ancestors 'self'",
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
