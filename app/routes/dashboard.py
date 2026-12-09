import pyodbc
from flask import Blueprint, abort, current_app, jsonify, render_template, session

from app.db import query_all, query_one
from app.routes.auth import login_required

dashboard = Blueprint("dashboard", __name__)


def get_floors() -> list[dict]:
    return query_all(
        """
        SELECT s.code AS section_code, s.name AS section_name,
               f.level_code, f.level_name, f.svg_key
        FROM dbo.floors f
        JOIN dbo.sections s ON s.section_id = f.section_id
        ORDER BY s.sort_order, f.sort_order
        """
    )


def get_room_statuses() -> dict[str, str]:
    rows = query_all("SELECT code, status FROM dbo.vw_location_status")
    return {r["code"]: r["status"] for r in rows}


def _last_check(location_id: int, kind: str) -> dict | None:
    return query_one(
        "SELECT TOP 1 check_id, submitted_at, inspector_name, witness_name FROM dbo.checks "
        "WHERE location_id = ? AND status = 'SUBMITTED' AND check_type = ? "
        "ORDER BY submitted_at DESC, check_id DESC",
        (location_id, kind),
    )


def _fmt(d):
    return d.strftime("%Y-%m-%d") if d else None


def get_room_detail(code: str) -> dict | None:
    loc = query_one(
        """
        SELECT l.location_id, l.code, l.name, l.occupant_name, v.status,
               s.code AS section_code, f.level_code
        FROM dbo.locations l
        JOIN dbo.floors f   ON f.floor_id = l.floor_id
        JOIN dbo.sections s ON s.section_id = f.section_id
        LEFT JOIN dbo.vw_location_status v ON v.location_id = l.location_id
        WHERE l.code = ?
        """,
        (code,),
    )
    if loc is None:
        return None

    last_cond = _last_check(loc["location_id"], "CONDITION")
    last_insp = _last_check(loc["location_id"], "INSPECTION")
    cond_id = last_cond["check_id"] if last_cond else None
    insp_id = last_insp["check_id"] if last_insp else None
    latest_check = query_one(
        """
        SELECT TOP 1 check_id
        FROM dbo.checks
        WHERE location_id = ? AND status = 'SUBMITTED'
        ORDER BY submitted_at DESC, check_id DESC
        """,
        (loc["location_id"],),
    )

    condition = query_all(
        """
        SELECT ci.name AS item, cs.name AS state
        FROM dbo.check_condition_results r
        JOIN dbo.condition_items ci  ON ci.condition_item_id = r.condition_item_id
        JOIN dbo.condition_states cs ON cs.state_id = r.state_id
        WHERE r.check_id = ?
        ORDER BY ci.sort_order, ci.name
        """,
        (cond_id,),
    ) if cond_id else []

    inspection = query_all(
        """
        SELECT ii.name AS item, r.result, r.note
        FROM dbo.inspection_results r
        JOIN dbo.inspection_items ii ON ii.inspection_item_id = r.inspection_item_id
        WHERE r.check_id = ?
        ORDER BY ii.sort_order, ii.name
        """,
        (insp_id,),
    ) if insp_id else []

    inventory = query_all(
        """
        SELECT it.name AS item, it.description, li.expected_qty AS expected,
               r.actual_qty AS actual, r.note
        FROM dbo.location_inventory li
        JOIN dbo.item_types it ON it.item_type_id = li.item_type_id
        LEFT JOIN dbo.check_inventory_results r
               ON r.item_type_id = li.item_type_id AND r.check_id = ?
        WHERE li.location_id = ?
        ORDER BY it.name
        """,
        (latest_check["check_id"] if latest_check else None, loc["location_id"]),
    )

    tickets = query_all(
        "SELECT title, status FROM dbo.tickets "
        "WHERE location_id = ? AND status IN ('OPEN','IN_PROGRESS') "
        "ORDER BY created_at DESC",
        (loc["location_id"],),
    )

    return {
        "room": loc["code"],
        "name": loc["name"],
        "occupant": loc["occupant_name"],
        "status": loc["status"] or "ok",
        "section": loc["section_code"],
        "level": loc["level_code"],
        "last_condition": _fmt(last_cond["submitted_at"]) if last_cond else None,
        "last_inspection": _fmt(last_insp["submitted_at"]) if last_insp else None,
        "last_condition_by": last_cond["inspector_name"] if last_cond else None,
        "last_inspection_by": last_insp["inspector_name"] if last_insp else None,
        "condition": condition,
        "inspection": inspection,
        "inventory": inventory,
        "tickets": tickets,
    }


@dashboard.route("/dashboard")
@login_required
def index():
    floors = get_floors()
    sections = list({f["section_code"]: f["section_name"] for f in floors}.items())
    levels = list({f["level_code"]: f["level_name"] for f in floors}.items())
    floor_map = {f"{f['section_code']}|{f['level_code']}": f["svg_key"] for f in floors}
    return render_template(
        "dashboard.html",
        sections=sections,
        levels=levels,
        floor_map=floor_map,
        can_check=True,
    )


@dashboard.route("/api/room-status")
@login_required
def room_status():
    try:
        return jsonify(get_room_statuses())
    except pyodbc.Error:
        current_app.logger.exception("room-status query failed")
        return jsonify(error="database unavailable"), 503


@dashboard.route("/api/room/<room>")
@login_required
def room_detail(room: str):
    try:
        detail = get_room_detail(room)
    except pyodbc.Error:
        current_app.logger.exception("room detail query failed")
        return jsonify(error="database unavailable"), 503
    if detail is None:
        abort(404)
    return jsonify(detail)
