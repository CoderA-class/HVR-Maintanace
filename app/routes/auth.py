import re
import secrets
import time
import unicodedata
from functools import wraps

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from app.db import DB_INTEGRITY_ERROR_TYPES, database_backend, execute, query_one, transaction
from app.services.check_image_service import (
    CheckImageStorageError,
    STORAGE_PATH,
    delete_stored_check_images,
)

auth = Blueprint("auth", __name__)
SESSION_RECHECK_SECONDS = 60
_GENERIC_ERROR = "Wrong username or password."
_DUMMY_HASH = generate_password_hash(secrets.token_hex(16))
_BOOTSTRAP_USERNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,49}\Z")
_MIN_BOOTSTRAP_TOKEN_LENGTH = 32
_MIN_PASSWORD_LENGTH = 10
_ADMIN_BOOTSTRAP_LOCK_ID = 938475692014531


def csrf_token() -> str:
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(32)
    return session["_csrf"]


def _csrf_ok() -> bool:
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        body = {}
    sent = (
        request.form.get("_csrf", "")
        or request.headers.get("X-CSRF-Token", "")
        or body.get("_csrf", "")
    )
    expected = session.get("_csrf", "")
    return (
        isinstance(sent, str)
        and bool(sent)
        and isinstance(expected, str)
        and secrets.compare_digest(sent.encode("utf-8"), expected.encode("utf-8"))
    )


@auth.app_context_processor
def _inject_csrf():
    return {"csrf_token": csrf_token}


def _safe_next(target: str | None) -> str:
    if (
        target
        and target.startswith("/")
        and not target.startswith(("//", "/\\"))
        and not any(unicodedata.category(char) == "Cc" for char in target)
    ):
        return target
    return url_for("dashboard.index")


def _audit(user_id, action: str, detail: str | None = None) -> None:
    try:
        execute(
            "INSERT INTO dbo.audit_log (user_id, action, entity, detail, ip_address) "
            "VALUES (?, ?, 'user', ?, ?)",
            (user_id, action, detail, request.remote_addr),
        )
    except Exception:
        current_app.logger.exception("Could not write audit log")


def _find_user(username: str) -> dict | None:
    return query_one(
        """
        SELECT u.user_id, u.username, u.full_name, u.password_hash, u.is_active,
               u.failed_attempts, u.session_version, r.code AS role
        FROM dbo.users u
        JOIN dbo.roles r ON r.role_id = u.role_id
        WHERE LOWER(u.username) = LOWER(?)
        """,
        (username,),
    )


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            if request.path.startswith("/api/"):
                return jsonify(error="authentication required"), 401
            return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
        now = time.time()
        checked = session.get("_checked_at", 0)
        needs_check = (
            not isinstance(checked, (int, float))
            or now - checked > SESSION_RECHECK_SECONDS
            or not session.get("role")
            or not session.get("username")
            or not isinstance(session.get("_session_version"), int)
        )
        if needs_check:
            current_user = query_one(
                """
                SELECT u.username, u.full_name, u.is_active, u.session_version, r.code AS role
                FROM dbo.users u
                JOIN dbo.roles r ON r.role_id = u.role_id
                WHERE u.user_id = ?
                """,
                (session["user_id"],),
            )
            if (
                current_user is None
                or not current_user["is_active"]
                or current_user["session_version"] != session.get("_session_version")
            ):
                session.clear()
                if request.path.startswith("/api/"):
                    return jsonify(error="authentication required"), 401
                return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
            session.update(
                username=current_user["username"],
                full_name=current_user["full_name"],
                role=current_user["role"],
                _session_version=current_user["session_version"],
                _checked_at=now,
            )
        return view(*args, **kwargs)

    return wrapped


def roles_required(*roles: str):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if session.get("role") not in roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


@auth.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET" and session.get("user_id"):
        return redirect(url_for("dashboard.index"))

    next_url = request.values.get("next", "")
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if not _csrf_ok():
            flash("Your session expired. Please try again.", "bad")
        else:
            user = _find_user(username) if username else None
            if user is None:
                check_password_hash(_DUMMY_HASH, password)
                flash(_GENERIC_ERROR, "bad")
                _audit(None, "login_failed", f"unknown user: {username[:50]}")
            elif user["is_active"] and check_password_hash(user["password_hash"], password):
                execute(
                    "UPDATE dbo.users SET failed_attempts = 0, locked_until = NULL, "
                    "last_login_at = SYSUTCDATETIME() WHERE user_id = ?",
                    (user["user_id"],),
                )
                session.clear()
                session.permanent = True
                session.update(
                    user_id=user["user_id"],
                    username=user["username"],
                    full_name=user["full_name"],
                    role=user["role"],
                    _session_version=user.get("session_version", 1),
                    _checked_at=time.time(),
                )
                _audit(user["user_id"], "login")
                flash("You signed in successfully.", "ok")
                return redirect(_safe_next(next_url))
            else:
                execute(
                    """
                    UPDATE dbo.users
                    SET failed_attempts = CASE WHEN failed_attempts < 1000 THEN failed_attempts + 1 ELSE 1000 END,
                        locked_until = NULL
                    WHERE user_id = ?
                    """,
                    (user["user_id"],),
                )
                _audit(user["user_id"], "login_failed")
                flash(_GENERIC_ERROR, "bad")

        login_url = url_for("auth.login", next=next_url) if next_url else url_for("auth.login")
        return redirect(login_url)

    return render_template("login.html", next_url=next_url)


def _admin_bootstrap_token() -> str:
    token = current_app.config.get("ADMIN_BOOTSTRAP_TOKEN", "")
    return token if _MIN_BOOTSTRAP_TOKEN_LENGTH <= len(token) <= 256 else ""


def _admin_account_exists() -> bool:
    return query_one(
        """
        SELECT 1 AS found
        FROM dbo.users u
        JOIN dbo.roles r ON r.role_id = u.role_id
        WHERE r.code = ?
        """,
        ("ADMIN",),
    ) is not None


def _render_admin_setup(form_error: str | None = None, status: int = 200):
    response = current_app.make_response(
        (render_template("setup_admin.html", form_error=form_error), status)
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@auth.route("/setup-admin", methods=["GET", "POST"])
def setup_admin():
    expected_token = _admin_bootstrap_token()
    if not expected_token:
        abort(404)

    if request.method == "GET":
        if _admin_account_exists():
            abort(404)
        return _render_admin_setup()

    if not _csrf_ok():
        abort(400)
    supplied_token = request.form.get("bootstrap_token", "")
    if not secrets.compare_digest(supplied_token, expected_token):
        return _render_admin_setup("Setup code is incorrect.", 403)

    username = request.form.get("username", "").strip()
    full_name = request.form.get("full_name", "").strip()
    password = request.form.get("password", "")
    password_confirm = request.form.get("password_confirm", "")
    error = None
    if not _BOOTSTRAP_USERNAME.fullmatch(username):
        error = "Username must be 3–50 characters using letters, numbers, periods, underscores, or hyphens."
    elif not full_name or len(full_name) > 100:
        error = "Enter a full name of up to 100 characters."
    elif len(password) < _MIN_PASSWORD_LENGTH:
        error = f"Password must be at least {_MIN_PASSWORD_LENGTH} characters."
    elif len(password) > 1024:
        error = "Password must be 1024 characters or fewer."
    elif password != password_confirm:
        error = "The passwords do not match."
    if error:
        return _render_admin_setup(error)

    password_hash = generate_password_hash(password)
    admin_exists = False
    try:
        with transaction() as cursor:
            if database_backend() == "supabase":
                cursor.execute("SELECT pg_advisory_xact_lock(?)", _ADMIN_BOOTSTRAP_LOCK_ID)
                cursor.execute("SELECT role_id FROM dbo.roles WHERE code = ?", "ADMIN")
            else:
                cursor.execute(
                    "SELECT role_id FROM dbo.roles WITH (UPDLOCK, HOLDLOCK) WHERE code = ?",
                    "ADMIN",
                )
            role = cursor.fetchone()
            if role is None:
                error = "The ADMIN role is not configured in the database."
            else:
                cursor.execute("SELECT 1 FROM dbo.users WHERE role_id = ?", role[0])
                admin_exists = cursor.fetchone() is not None
                if not admin_exists:
                    cursor.execute(
                        "SELECT 1 FROM dbo.users WHERE LOWER(username) = LOWER(?)", username
                    )
                    if cursor.fetchone() is not None:
                        error = "That username is already in use."
                    else:
                        cursor.execute(
                            """
                            INSERT INTO dbo.users (username, password_hash, full_name, role_id)
                            VALUES (?, ?, ?, ?)
                            """,
                            username,
                            password_hash,
                            full_name,
                            role[0],
                        )
    except DB_INTEGRITY_ERROR_TYPES:
        return _render_admin_setup("That username is already in use.")

    if admin_exists:
        abort(404)
    if error:
        return _render_admin_setup(error)

    flash("Administrator account created. Sign in with your new account.", "ok")
    return redirect(url_for("auth.login"))


@auth.route("/logout", methods=["POST"])
def logout():
    if not _csrf_ok():
        abort(400)
    user_id = session.get("user_id")
    pending = session.get("_pending_check_image_uploads", {})
    if isinstance(pending, dict):
        images = [
            {"storage_provider": "supabase", "storage_path": path}
            for paths in pending.values()
            if isinstance(paths, list)
            for path in paths
            if isinstance(path, str) and STORAGE_PATH.fullmatch(path)
        ]
        try:
            delete_stored_check_images(images)
        except CheckImageStorageError:
            current_app.logger.exception("Could not remove unfinished photo uploads at sign-out")
    session.clear()
    if user_id:
        _audit(user_id, "logout")
    flash("You have been signed out.", "info")
    return redirect(url_for("auth.login"))
