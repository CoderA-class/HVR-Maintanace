import secrets
import time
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

from app.db import execute, query_one
from app.services.check_image_service import (
    CheckImageStorageError,
    STORAGE_PATH,
    delete_stored_check_images,
)

auth = Blueprint("auth", __name__)
SESSION_RECHECK_SECONDS = 60
_GENERIC_ERROR = "Wrong username or password."
_DUMMY_HASH = generate_password_hash(secrets.token_hex(16))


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
    return bool(sent) and secrets.compare_digest(sent, session.get("_csrf", ""))


@auth.app_context_processor
def _inject_csrf():
    return {"csrf_token": csrf_token}


def _safe_next(target: str | None) -> str:
    if target and target.startswith("/") and not target.startswith(("//", "/\\")):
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
                previous_failures = max(0, int(user.get("failed_attempts") or 0))
                time.sleep(min(2.0, 0.125 * (2 ** min(previous_failures, 4))))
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
