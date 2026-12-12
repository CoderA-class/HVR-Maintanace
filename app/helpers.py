from flask import abort, current_app, request, session

from app.db import execute, query_one

WRITE_ROLES = ("ADMIN", "STAFF")

STATUS_LABELS = {"ok": "OK", "warn": "Attention", "bad": "Urgent", "stale": "Check overdue"}
TICKET_LABELS = {"OPEN": "Open", "IN_PROGRESS": "In progress", "DONE": "Done"}
TICKET_BADGE = {"OPEN": "bad", "IN_PROGRESS": "warn", "DONE": "ok"}


def get_room(code: str) -> dict:
    room = query_one(
        """
        SELECT l.location_id, l.code, l.name, l.occupant_name,
               s.name AS section_name, f.level_name
        FROM dbo.locations l
        JOIN dbo.floors f   ON f.floor_id = l.floor_id
        JOIN dbo.sections s ON s.section_id = f.section_id
        WHERE l.code = ? AND l.is_active = 1
        """,
        (code,),
    )
    if room is None:
        abort(404)
    return room


def audit(action: str, entity: str, detail: str | None = None) -> None:
    """Write to dbo.audit_log; never lets a logging problem break the request."""
    try:
        execute(
            "INSERT INTO dbo.audit_log (user_id, action, entity, detail, ip_address) "
            "VALUES (?, ?, ?, ?, ?)",
            (session.get("user_id"), action, entity, detail, request.remote_addr),
        )
    except Exception:
        current_app.logger.exception("Could not write audit log")
