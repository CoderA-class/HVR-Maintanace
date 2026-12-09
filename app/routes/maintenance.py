from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from app.db import execute, query_all
from app.helpers import audit
from app.routes.auth import _csrf_ok, roles_required

maintenance = Blueprint("maintenance", __name__)

STATUSES = ("OPEN", "IN_PROGRESS", "DONE")


@maintenance.route("/maintenance")
@roles_required("ADMIN")
def list_tickets():
    show = request.args.get("show", "active")
    where, params = "", ()
    if show == "active":
        where = "WHERE t.status IN ('OPEN','IN_PROGRESS')"
    elif show in STATUSES:
        where, params = "WHERE t.status = ?", (show,)
    else:
        show = "all"

    tickets = query_all(
        f"""
        SELECT t.ticket_id, l.code AS room, t.title, t.description, t.status,
               t.created_at, t.resolved_at, u.username AS reported_by
        FROM dbo.tickets t
        JOIN dbo.locations l ON l.location_id = t.location_id
        LEFT JOIN dbo.users u ON u.user_id = t.created_by
        {where}
        ORDER BY CASE t.status WHEN 'OPEN' THEN 0 WHEN 'IN_PROGRESS' THEN 1 ELSE 2 END,
                 t.created_at DESC
        """,
        params,
    )
    return render_template("maintenance.html", tickets=tickets, show=show, statuses=STATUSES)


@maintenance.route("/maintenance/<int:ticket_id>/status", methods=["POST"])
@roles_required("ADMIN")
def set_status(ticket_id: int):
    if not _csrf_ok():
        abort(400)
    status = request.form.get("status", "")
    if status not in STATUSES:
        abort(400)
    changed = execute(
        "UPDATE dbo.tickets SET status = ?, "
        "resolved_at = CASE WHEN ? = 'DONE' THEN SYSUTCDATETIME() ELSE NULL END "
        "WHERE ticket_id = ?",
        (status, status, ticket_id),
    )
    if changed == 0:
        abort(404)
    audit("ticket_status", "ticket", f"ticket {ticket_id} -> {status}")
    flash("Ticket updated.", "ok")
    return redirect(request.form.get("back") if (request.form.get("back") or "").startswith("/maintenance")
                    else url_for("maintenance.list_tickets"))
