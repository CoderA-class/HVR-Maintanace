from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from app.db import execute, query_all, query_one
from app.helpers import audit
from app.routes.auth import _csrf_ok, login_required

account = Blueprint("account", __name__)


@account.post("/account/language")
@login_required
def set_language():
    if not _csrf_ok():
        abort(400)
    language = request.form.get("language", "")
    if language not in {"en", "af"}:
        abort(400)
    session["language"] = language
    flash("Language saved.", "ok")
    return redirect(url_for("account.home"))


@account.route("/account", methods=["GET", "POST"])
@login_required
def home():
    user_id = session["user_id"]
    profile_error = False
    user = query_one(
        """
        SELECT u.username, u.full_name, r.code AS role, u.created_at, u.last_login_at
        FROM dbo.users u
        JOIN dbo.roles r ON r.role_id = u.role_id
        WHERE u.user_id = ?
        """,
        (user_id,),
    )
    if user is None:
        session.clear()
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        if not _csrf_ok():
            abort(400)
        full_name = request.form.get("full_name", "").strip()
        if not full_name or len(full_name) > 100:
            flash("Enter your name using 1 to 100 characters.", "bad")
            user["full_name"] = full_name
            profile_error = True
        else:
            execute(
                "UPDATE dbo.users SET full_name = ?, updated_at = SYSUTCDATETIME() WHERE user_id = ?",
                (full_name, user_id),
            )
            session["full_name"] = full_name
            audit("profile_updated", "user", "display name updated")
            flash("Profile saved.", "ok")
            return redirect(url_for("account.home"))

    is_admin = user["role"] == "ADMIN"
    if is_admin:
        recent_checks = query_all(
            """
            SELECT TOP 100 c.check_id, c.check_type, c.submitted_at,
                   c.inspector_name, l.code AS room_code, l.name AS room_name,
                   u.username AS submitted_by
            FROM dbo.checks c
            JOIN dbo.locations l ON l.location_id = c.location_id
            LEFT JOIN dbo.users u ON u.user_id = c.submitted_by
            WHERE c.status = 'SUBMITTED'
            ORDER BY c.submitted_at DESC, c.check_id DESC
            """
        )
    else:
        recent_checks = query_all(
            """
            SELECT TOP 100 c.check_id, c.check_type, c.submitted_at,
                   c.inspector_name, l.code AS room_code, l.name AS room_name,
                   u.username AS submitted_by
            FROM dbo.checks c
            JOIN dbo.locations l ON l.location_id = c.location_id
            LEFT JOIN dbo.users u ON u.user_id = c.submitted_by
            WHERE c.status = 'SUBMITTED' AND c.submitted_by = ?
            ORDER BY c.submitted_at DESC, c.check_id DESC
            """,
            (user_id,),
        )

    return render_template(
        "account.html",
        user=user,
        is_admin=is_admin,
        profile_error=profile_error,
        recent_checks=recent_checks,
    )
