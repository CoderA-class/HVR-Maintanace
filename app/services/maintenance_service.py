from app.db import execute, query_all
from app.helpers import audit

STATUSES = ("OPEN", "IN_PROGRESS", "DONE")


def get_tickets(show: str) -> tuple[list[dict], str]:
    where, params = "", ()
    if show == "active":
        where = "WHERE t.status IN ('OPEN','IN_PROGRESS')"
    elif show in STATUSES:
        where = "WHERE t.status IN ('CLOSED', 'RESOLVED')" if show == "DONE" else "WHERE t.status = ?"
        params = () if show == "DONE" else (show,)
    else:
        show = "all"

    tickets = query_all(
        f"""
        SELECT t.ticket_id, l.code AS room, t.title, t.description,
               CASE WHEN t.status IN ('CLOSED', 'RESOLVED') THEN 'DONE' ELSE t.status END AS status,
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
    return tickets, show


def update_ticket_status(ticket_id: int, status: str) -> bool:
    if status not in STATUSES:
        raise ValueError("Unsupported maintenance ticket status.")
    stored_status = "CLOSED" if status == "DONE" else status
    changed = execute(
        "UPDATE dbo.tickets SET status = ?, "
        "resolved_at = CASE WHEN ? = 'DONE' THEN SYSUTCDATETIME() ELSE NULL END "
        "WHERE ticket_id = ?",
        (stored_status, status, ticket_id),
    )
    if changed:
        audit("ticket_status", "ticket", f"ticket {ticket_id} -> {status}")
    return changed > 0
