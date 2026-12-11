from urllib.parse import urlsplit

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from app.routes.auth import _csrf_ok, _safe_next, roles_required
from app.services.maintenance_service import (
    STATUSES,
    get_tickets,
    update_ticket_status,
)

maintenance = Blueprint("maintenance", __name__)


@maintenance.route("/maintenance")
@roles_required("ADMIN")
def list_tickets():
    show = request.args.get("show", "active")
    tickets, show = get_tickets(show)
    return render_template("maintenance.html", tickets=tickets, show=show, statuses=STATUSES)


@maintenance.route("/maintenance/<int:ticket_id>/status", methods=["POST"])
@roles_required("ADMIN")
def set_status(ticket_id: int):
    if not _csrf_ok():
        abort(400)
    status = request.form.get("status", "")
    if status not in STATUSES:
        abort(400)
    if not update_ticket_status(ticket_id, status):
        abort(404)
    flash("Ticket updated.", "ok")
    back = request.form.get("back", "")
    safe_back = _safe_next(back)
    if safe_back == back and urlsplit(back).path == url_for("maintenance.list_tickets"):
        return redirect(safe_back)
    return redirect(url_for("maintenance.list_tickets"))
