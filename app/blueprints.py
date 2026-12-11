from flask import Flask, jsonify, render_template, request, session

from app.db import DB_ERROR_TYPES
from app.routes.admin import admin
from app.routes.account import account
from app.helpers import STATUS_LABELS, TICKET_BADGE, TICKET_LABELS, WRITE_ROLES
from app.routes.auth import _csrf_ok, auth
from app.routes.checks import checks
from app.routes.dashboard import dashboard
from app.routes.exports import exports
from app.routes.home import home
from app.routes.inventory import inventory
from app.routes.maintenance import maintenance
from app.routes.rooms import rooms


def register_blueprints(app: Flask) -> None:
    for bp in (
        auth,
        home,
        dashboard,
        rooms,
        checks,
        maintenance,
        inventory,
        exports,
        admin,
        account,
    ):
        app.register_blueprint(bp)

    @app.context_processor
    def _shared():
        return {
            "STATUS_LABELS": STATUS_LABELS,
            "TICKET_LABELS": TICKET_LABELS,
            "TICKET_BADGE": TICKET_BADGE,
            "can_write": session.get("role") in WRITE_ROLES,
        }

    def _error(code: int, title: str, text: str):
        if request.path.startswith("/api/"):
            return jsonify(error=title), code
        return render_template("error.html", code=code, title=title, text=text), code

    @app.errorhandler(400)
    def _400(e):
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and not _csrf_ok():
            message = "Your session expired — reload the page and try again."
            is_fetch = (
                request.is_json
                or request.headers.get("X-Requested-With") == "XMLHttpRequest"
                or request.headers.get("Sec-Fetch-Mode") == "cors"
                or request.accept_mimetypes.best == "application/json"
            )
            if is_fetch:
                return jsonify(error=message), 400
            return render_template(
                "error.html", code=400, title="Your session expired", text=message
            ), 400
        return _error(
            400,
            "Request not accepted",
            getattr(e, "description", None) or "Please go back and try again.",
        )

    @app.errorhandler(403)
    def _403(e):
        return _error(
            403,
            "No access",
            "Your account is not allowed to do this. Ask an administrator if you need access.",
        )

    @app.errorhandler(404)
    def _404(e):
        return _error(404, "Page not found", "That page or room does not exist.")

    @app.errorhandler(503)
    def _503(e):
        return _error(
            503, "Not available", getattr(e, "description", None) or "Please try again in a moment."
        )

    @app.errorhandler(413)
    def _413(e):
        return _error(413, "Upload too large", "The uploaded files exceed the request size limit.")

    @app.errorhandler(500)
    def _500(e):
        app.logger.exception("unhandled application error")
        return _error(
            500, "Something went wrong", "An unexpected error occurred. Please try again."
        )

    def _db(e):
        app.logger.exception("database error")
        return _error(
            503,
            "Database unavailable",
            "The database could not be reached. Please try again in a moment.",
        )

    for db_error in DB_ERROR_TYPES:
        app.register_error_handler(db_error, _db)
