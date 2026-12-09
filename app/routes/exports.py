import csv
import io
from datetime import datetime

from flask import Blueprint, Response, abort, render_template, request

from app.compliance import compliance_rows
from app.db import query_all
from app.helpers import audit
from app.periods import CONDITION, INSPECTION
from app.routes.auth import roles_required

exports = Blueprint("exports", __name__)
REPORT_TYPES = {
    "all": "All records",
    CONDITION: "Condition check",
    INSPECTION: "Inspection",
    "TICKET": "Problem report",
}
RECORD_STATUSES = {"SUBMITTED", "OPEN", "IN_PROGRESS", "DONE"}

# name -> (title, description, takes_date_range)
DATASETS = {
    "rooms": ("Rooms", "Every room with its status, last check and open tickets.", False),
    "compliance": ("Check schedule", "Which rooms have had their condition check and inspection this period.", False),
    "checks": ("Checks and inspections", "One row per submitted check or inspection.", True),
    "check-details": ("Check details", "Every answer from every check: condition states, inventory counts, inspection results.", True),
    "inventory": ("Inventory", "Expected vs. counted quantity per room (latest completed check).", False),
    "tickets": ("Maintenance tickets", "All tickets with status and dates.", True),
}


def _parse_date(name: str):
    raw = request.args.get(name, "").strip()
    if not raw:
        return None
    try:
        return datetime.strptime(raw, "%Y-%m-%d")
    except ValueError:
        abort(400, description=f"'{name}' must look like 2026-12-31")


def _range(column: str):
    """SQL fragment + params for the optional ?from=&to= filter."""
    sql, params = "", []
    start, end = _parse_date("from"), _parse_date("to")
    if start:
        sql += f" AND {column} >= ?"
        params.append(start)
    if end:
        sql += f" AND {column} < DATEADD(DAY, 1, ?)"
        params.append(end)
    return sql, tuple(params)


def _data(name: str):
    """Return (headers, list of row lists) for a dataset."""
    if name == "rooms":
        rows = query_all(
            """
            SELECT l.code, s.name AS section_name, f.level_name, v.status, v.last_check_at,
                   (SELECT COUNT(*) FROM dbo.tickets t
                     WHERE t.location_id = l.location_id AND t.status IN ('OPEN','IN_PROGRESS')) AS open_tickets
            FROM dbo.locations l
            JOIN dbo.floors f   ON f.floor_id = l.floor_id
            JOIN dbo.sections s ON s.section_id = f.section_id
            LEFT JOIN dbo.vw_location_status v ON v.location_id = l.location_id
            ORDER BY s.sort_order, f.sort_order, l.code
            """
        )
        head = ["Room", "Section", "Level", "Status", "Last check", "Open tickets"]
        keys = ["code", "section_name", "level_name", "status", "last_check_at", "open_tickets"]

    elif name == "compliance":
        rows, cond, insp = compliance_rows()
        head = ["Room", "Section", "Level",
                f"Condition check {cond['label']}", f"Inspection {insp['label']}"]
        keys = ["code", "section_name", "level_name", "condition_done", "inspection_done"]

    elif name == "checks":
        extra, params = _range("c.submitted_at")
        rows = query_all(
            f"""
            SELECT c.check_id, l.code AS room, c.check_type, c.submitted_at,
                   c.inspector_name, u.username AS submitted_by, c.notes
            FROM dbo.checks c
            JOIN dbo.locations l ON l.location_id = c.location_id
            LEFT JOIN dbo.users u ON u.user_id = c.submitted_by
            WHERE c.status = 'SUBMITTED' {extra}
            ORDER BY c.submitted_at DESC, c.check_id DESC
            """,
            params,
        )
        head = ["Check ID", "Room", "Type", "Submitted at", "Inspector", "Submitted by", "Notes"]
        keys = ["check_id", "room", "check_type", "submitted_at", "inspector_name", "submitted_by", "notes"]

    elif name == "check-details":
        extra, params = _range("c.submitted_at")
        base = """
            FROM dbo.checks c
            JOIN dbo.locations l ON l.location_id = c.location_id
        """
        sql = f"""
            SELECT c.check_id, l.code AS room, c.check_type, c.submitted_at,
                   N'Condition' AS category, ci.name AS item, cs.name AS result,
                   NULL AS quantity, r.note
            {base}
            JOIN dbo.check_condition_results r ON r.check_id = c.check_id
            JOIN dbo.condition_items ci  ON ci.condition_item_id = r.condition_item_id
            JOIN dbo.condition_states cs ON cs.state_id = r.state_id
            WHERE c.status = 'SUBMITTED' {extra}
            UNION ALL
            SELECT c.check_id, l.code, c.check_type, c.submitted_at,
                   N'Inventory', it.name,
                   CASE WHEN r.actual_qty = 0 THEN N'Missing' ELSE N'Present' END,
                   r.actual_qty, r.note
            {base}
            JOIN dbo.check_inventory_results r ON r.check_id = c.check_id
            JOIN dbo.item_types it ON it.item_type_id = r.item_type_id
            WHERE c.status = 'SUBMITTED' {extra}
            UNION ALL
            SELECT c.check_id, l.code, c.check_type, c.submitted_at,
                   ii.category, ii.name, r.result, NULL, r.note
            {base}
            JOIN dbo.inspection_results r ON r.check_id = c.check_id
            JOIN dbo.inspection_items ii ON ii.inspection_item_id = r.inspection_item_id
            WHERE c.status = 'SUBMITTED' {extra}
            ORDER BY submitted_at DESC, check_id DESC
        """
        rows = query_all(sql, params * 3)
        head = ["Check ID", "Room", "Type", "Submitted at", "Category", "Item", "Result", "Quantity", "Note"]
        keys = ["check_id", "room", "check_type", "submitted_at", "category", "item", "result", "quantity", "note"]

    elif name == "inventory":
        rows = query_all(
            """
            WITH last_check AS (
                SELECT location_id, check_id,
                       ROW_NUMBER() OVER (
                           PARTITION BY location_id
                           ORDER BY submitted_at DESC, check_id DESC
                       ) AS row_num
                FROM dbo.checks
                WHERE status = 'SUBMITTED'
            )
            SELECT l.code AS room, it.name AS item, li.expected_qty AS expected,
                   r.actual_qty AS actual,
                   CASE WHEN r.actual_qty IS NULL THEN NULL ELSE r.actual_qty - li.expected_qty END AS difference
            FROM dbo.location_inventory li
            JOIN dbo.locations l   ON l.location_id = li.location_id
            JOIN dbo.item_types it ON it.item_type_id = li.item_type_id
            LEFT JOIN last_check lc ON lc.location_id = l.location_id AND lc.row_num = 1
            LEFT JOIN dbo.check_inventory_results r
                   ON r.check_id = lc.check_id AND r.item_type_id = li.item_type_id
            ORDER BY l.code, it.name
            """
        )
        head = ["Room", "Item", "Expected", "Counted", "Difference"]
        keys = ["room", "item", "expected", "actual", "difference"]

    elif name == "tickets":
        extra, params = _range("t.created_at")
        rows = query_all(
            f"""
            SELECT t.ticket_id, l.code AS room, t.title, t.description,
                   CASE WHEN t.status IN ('CLOSED', 'RESOLVED')
                        THEN 'DONE' ELSE t.status END AS status,
                   t.created_at, t.resolved_at, u.username AS reported_by
            FROM dbo.tickets t
            JOIN dbo.locations l ON l.location_id = t.location_id
            LEFT JOIN dbo.users u ON u.user_id = t.created_by
            WHERE 1 = 1 {extra}
            ORDER BY t.created_at DESC
            """,
            params,
        )
        head = ["Ticket", "Room", "Title", "Description", "Status", "Created", "Resolved", "Reported by"]
        keys = ["ticket_id", "room", "title", "description", "status", "created_at", "resolved_at", "reported_by"]
    else:
        abort(404)

    return head, [[r[k] for k in keys] for r in rows]


def _cell(v):
    """Excel treats cells starting with = + - @ (or tab/CR) as formulas, so neutralise text that does."""
    if isinstance(v, str) and v.lstrip()[:1] in ("=", "+", "-", "@", "\t", "\r") or (
        isinstance(v, str) and v[:1] in ("\t", "\r")
    ):
        return "'" + v
    return v


def _csv_bytes(head, rows) -> bytes:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(head)
    for r in rows:
        w.writerow(["" if v is None else _cell(v) for v in r])
    return out.getvalue().encode("utf-8-sig")   # BOM so Excel reads accents correctly


def _xlsx_bytes(head, rows, title: str) -> bytes:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font
    except ImportError:
        abort(503, description="Excel export is not installed. Run: pip install openpyxl (or use CSV).")
    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append([_cell(v) for v in r])
    ws.freeze_panes = "A2"
    for i, h in enumerate(head, start=1):
        longest = max([len(str(h))] + [len(str(r[i - 1])) for r in rows[:200] if r[i - 1] is not None])
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = min(longest + 2, 50)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _report_records():
    start = _parse_date("from")
    end = _parse_date("to")
    if start and end and start > end:
        abort(400, description="The start date must be on or before the end date.")

    record_type = request.args.get("type", "all").upper()
    if record_type == "ALL":
        record_type = "all"
    if record_type not in REPORT_TYPES:
        abort(400, description="Choose a valid report type.")
    room_code = request.args.get("room", "").strip()
    if len(room_code) > 30:
        abort(400, description="Room code is too long.")
    status = request.args.get("status", "").upper()
    if status and status not in RECORD_STATUSES:
        abort(400, description="Choose a valid report status.")

    records = []
    if record_type in {"all", CONDITION, INSPECTION} and status in {"", "SUBMITTED"}:
        conditions = ["c.status = 'SUBMITTED'"]
        params = []
        if start:
            conditions.append("c.submitted_at >= ?")
            params.append(start)
        if end:
            conditions.append("c.submitted_at < DATEADD(DAY, 1, ?)")
            params.append(end)
        if room_code:
            conditions.append("l.code = ?")
            params.append(room_code)
        if record_type in {CONDITION, INSPECTION}:
            conditions.append("c.check_type = ?")
            params.append(record_type)
        rows = query_all(
            f"""
            SELECT c.check_id, c.submitted_at, c.check_type, c.inspector_name,
                   c.witness_name, c.notes, l.code AS room,
                   u.username AS submitted_by
            FROM dbo.checks c
            JOIN dbo.locations l ON l.location_id = c.location_id
            LEFT JOIN dbo.users u ON u.user_id = c.submitted_by
            WHERE {' AND '.join(conditions)}
            ORDER BY c.submitted_at DESC, c.check_id DESC
            """,
            tuple(params),
        )
        for row in rows:
            records.append({
                **row,
                "record_type": row["check_type"],
                "person": row["inspector_name"],
                "summary": row["notes"],
                "status": "Submitted",
                "record_id": row["check_id"],
            })

    if record_type in {"all", "TICKET"} and status in {"", "OPEN", "IN_PROGRESS", "DONE"}:
        conditions = ["1 = 1"]
        params = []
        if start:
            conditions.append("t.created_at >= ?")
            params.append(start)
        if end:
            conditions.append("t.created_at < DATEADD(DAY, 1, ?)")
            params.append(end)
        if room_code:
            conditions.append("l.code = ?")
            params.append(room_code)
        if status:
            conditions.append("t.status = ?")
            params.append("CLOSED" if status == "DONE" else status)
        rows = query_all(
            f"""
            SELECT t.ticket_id, t.created_at AS submitted_at, t.title, t.description,
                   CASE WHEN t.status IN ('CLOSED', 'RESOLVED')
                        THEN 'DONE' ELSE t.status END AS status,
                   l.code AS room, u.username AS submitted_by
            FROM dbo.tickets t
            JOIN dbo.locations l ON l.location_id = t.location_id
            LEFT JOIN dbo.users u ON u.user_id = t.created_by
            WHERE {' AND '.join(conditions)}
            ORDER BY t.created_at DESC, t.ticket_id DESC
            """,
            tuple(params),
        )
        for row in rows:
            records.append({
                **row,
                "record_type": "TICKET",
                "person": row["submitted_by"],
                "summary": row["title"] + (f": {row['description']}" if row["description"] else ""),
                "record_id": row["ticket_id"],
            })

    records.sort(key=lambda row: row["submitted_at"], reverse=True)
    return records, record_type, room_code, status, start, end


@exports.route("/reports")
@roles_required("ADMIN")
def index():
    records, record_type, room_code, status, start, end = _report_records()
    rooms = query_all(
        "SELECT code, name FROM dbo.locations WHERE is_active = 1 ORDER BY code"
    )
    return render_template(
        "reports.html",
        records=records,
        record_type=record_type,
        room_code=room_code,
        status=status,
        start=start,
        end=end,
        rooms=rooms,
        report_types=REPORT_TYPES,
    )


@exports.route("/reports/export/<fmt>")
@roles_required("ADMIN")
def download_records(fmt: str):
    if fmt not in {"csv", "xlsx"}:
        abort(404)
    records, record_type, room_code, status, _, _ = _report_records()
    headers = ["Record ID", "Date (UTC)", "Room", "Type", "Person", "Summary", "Status", "Submitted by"]
    values = [
        [
            row["record_id"],
            row["submitted_at"],
            row["room"],
            REPORT_TYPES[row["record_type"]],
            row["person"],
            row["summary"],
            row["status"],
            row["submitted_by"],
        ]
        for row in records
    ]
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    filename = f"hvr-reports-{stamp}.{fmt}"
    if fmt == "csv":
        body, mime = _csv_bytes(headers, values), "text/csv; charset=utf-8"
    else:
        body = _xlsx_bytes(headers, values, "Reports")
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    audit(
        "export",
        "report",
        f"filtered records ({record_type}; room={room_code or 'all'}; status={status or 'all'}; {len(records)} rows)",
    )
    response = Response(body, mimetype=mime)
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@exports.route("/export/<name>/<fmt>")
@roles_required("ADMIN")
def download(name: str, fmt: str):
    if name not in DATASETS or fmt not in ("csv", "xlsx"):
        abort(404)
    head, rows = _data(name)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    filename = f"hvr-{name}-{stamp}.{fmt}"
    if fmt == "csv":
        body, mime = _csv_bytes(head, rows), "text/csv; charset=utf-8"
    else:
        body = _xlsx_bytes(head, rows, DATASETS[name][0])
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    audit("export", "report", f"{name}.{fmt} ({len(rows)} rows)")
    resp = Response(body, mimetype=mime)
    resp.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp
