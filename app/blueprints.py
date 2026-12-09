import pyodbc
from flask import Flask, jsonify, render_template, request, session

from app.routes.admin import admin
from app.routes.account import account
from app.helpers import STATUS_LABELS, TICKET_BADGE, TICKET_LABELS, WRITE_ROLES
from app.routes.auth import auth
from app.routes.checks import checks
from app.routes.dashboard import dashboard
from app.routes.exports import exports
from app.routes.home import home
from app.routes.inventory import inventory
from app.routes.maintenance import maintenance
from app.routes.rooms import rooms


def register_blueprints(app: Flask) -> None:
    for bp in (auth, home, dashboard, rooms, checks, maintenance, inventory, exports, admin, account):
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
        return _error(400, "Request not accepted", getattr(e, "description", None) or "Please go back and try again.")

    @app.errorhandler(403)
    def _403(e):
        return _error(403, "No access", "Your account is not allowed to do this. Ask an administrator if you need access.")

    @app.errorhandler(404)
    def _404(e):
        return _error(404, "Page not found", "That page or room does not exist.")

    @app.errorhandler(503)
    def _503(e):
        return _error(503, "Not available", getattr(e, "description", None) or "Please try again in a moment.")

    @app.errorhandler(413)
    def _413(e):
        return _error(413, "Upload too large", "Floorplan files must be 2 MB or smaller.")

    @app.errorhandler(pyodbc.Error)
    def _db(e):
        app.logger.exception("database error")
        return _error(503, "Database unavailable", "The database could not be reached. Please try again in a moment.")
