import base64
import io
import re
from xml.sax.saxutils import escape

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, session, url_for

from app.compliance import compliance_rows
from app.db import query_all, query_one, transaction
from app.helpers import audit, get_room
from app.periods import CONDITION, INSPECTION, LABELS, period, today_utc
from app.signatures import signature_bytes
from app.routes.auth import _csrf_ok, login_required, roles_required

checks = Blueprint("checks", __name__)

KINDS = {"condition": CONDITION, "inspection": INSPECTION}
MAX_QTY = 100000


# ---------------------------------------------------------------- data

def _condition_data(location_id: int):
    items = query_all(
        "SELECT condition_item_id AS id, name FROM dbo.condition_items "
        "WHERE is_active = 1 ORDER BY sort_order, name"
    )
    states = query_all("SELECT state_id AS id, name FROM dbo.condition_states ORDER BY state_id")
    inventory = query_all(
        """
        SELECT it.item_type_id AS id, it.name, it.description,
               li.expected_qty AS expected
        FROM dbo.location_inventory li
        JOIN dbo.item_types it ON it.item_type_id = li.item_type_id
        WHERE li.location_id = ?
          AND it.is_active = 1
        ORDER BY it.name
        """,
        (location_id,),
    )
    return items, states, inventory


def _room_inventory(location_id: int):
    return query_all(
        """
        SELECT it.item_type_id AS id, it.name, it.description,
               li.expected_qty AS expected
        FROM dbo.location_inventory li
        JOIN dbo.item_types it ON it.item_type_id = li.item_type_id
        WHERE li.location_id = ? AND it.is_active = 1
        ORDER BY it.name
        """,
        (location_id,),
    )


def _inspection_groups():
    rows = query_all(
        "SELECT inspection_item_id AS id, category, name FROM dbo.inspection_items "
        "WHERE is_active = 1 ORDER BY sort_order, name"
    )
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(r["category"], []).append(r)
    return rows, list(groups.items())


def _done_at(location_id: int, kind: str, start):
    row = query_one(
        "SELECT MAX(submitted_at) AS at FROM dbo.checks "
        "WHERE location_id = ? AND status = 'SUBMITTED' AND check_type = ? AND submitted_at >= ?",
        (location_id, kind, start),
    )
    return row["at"] if row else None


# ---------------------------------------------------------------- forms

@checks.route("/room/<code>/check", methods=["GET", "POST"])
@login_required
def check_form(code: str):
    room = get_room(code)
    kind_key = request.values.get("type", "condition").lower()
    if kind_key not in KINDS:
        abort(404)
    kind = KINDS[kind_key]
    per = period(kind)

    ctx = {
        "room": room,
        "kind": kind,
        "kind_key": kind_key,
        "label": LABELS[kind],
        "period": per,
        "errors": None,
        "form": {},
        "today": today_utc().isoformat(),
        "done_at": _done_at(room["location_id"], kind, per["start"]),
    }

    if kind == CONDITION:
        items, states, inventory = _condition_data(room["location_id"])
        ctx.update(items=items, states=states, inventory=inventory)
    else:
        items, groups = _inspection_groups()
        inventory = _room_inventory(room["location_id"])
        ctx.update(items=items, groups=groups, inventory=inventory)

    if request.method == "GET":
        return render_template("check_form.html", **ctx)

    if not _csrf_ok():
        abort(400)

    ctx["form"] = request.form
    notes = request.form.get("notes", "").strip()[:1000] or None
    missing: list[str] = []
    inspector_name = request.form.get("inspector_name", "").strip()
    inspector_signature = signature_bytes(request.form.get("inspector_signature", ""))
    witness_name = request.form.get("witness_name", "").strip()
    witness_signature = signature_bytes(request.form.get("witness_signature", ""))

    if not inspector_name or len(inspector_name) > 100:
        missing.append("inspector name")
    if inspector_signature is None:
        missing.append("inspector signature")
    if not witness_name or len(witness_name) > 100:
        missing.append("student name" if kind == INSPECTION else "second signatory name")
    if witness_signature is None:
        missing.append("student signature" if kind == INSPECTION else "second signature")

    counts = {}
    for inv in inventory:
        present = request.form.get(f"inv_present_{inv['id']}", "")
        raw = request.form.get(f"inv_{inv['id']}", "").strip()
        note = request.form.get(f"inv_note_{inv['id']}", "").strip()[:500] or None
        if present == "NO":
            counts[inv["id"]] = (0, note)
        elif present == "YES":
            if raw.isdigit() and len(raw) <= 5 and 0 < int(raw) < MAX_QTY:
                counts[inv["id"]] = (int(raw), note)
            else:
                missing.append(f"{inv['name']} (total count)")
        else:
            missing.append(f"{inv['name']} (yes/no)")

    if kind == CONDITION:
        valid_states = {str(s["id"]) for s in states}
        answers = {}
        for it in items:
            raw = request.form.get(f"cond_{it['id']}", "")
            if raw.isdigit() and raw in valid_states:
                answers[it["id"]] = int(raw)
            else:
                missing.append(it["name"])
    else:
        answers, failed = {}, []
        for it in items:
            raw = request.form.get(f"insp_{it['id']}", "")
            note = request.form.get(f"note_{it['id']}", "").strip()[:500] or None
            if raw not in ("PASS", "FAIL", "NA"):
                missing.append(it["name"])
                continue
            answers[it["id"]] = (raw, note)
            if raw == "FAIL":
                failed.append(it)

    if missing:
        unique_missing = list(dict.fromkeys(missing))
        shown = ", ".join(unique_missing[:8]) + (" ..." if len(unique_missing) > 8 else "")
        ctx["errors"] = f"Please complete the required fields. Missing or invalid: {shown}"
        return render_template("check_form.html", **ctx), 400

    with transaction() as cur:
        cur.execute(
            """
            INSERT INTO dbo.checks (
                location_id, checked_by, check_type, status, submitted_at,
                submitted_by, notes, inspector_name, inspector_signature,
                witness_name, witness_signature
            )
            OUTPUT INSERTED.check_id
            VALUES (?, ?, ?, 'SUBMITTED', SYSUTCDATETIME(), ?, ?, ?, ?, ?, ?)
            """,
            (
                room["location_id"],
                session.get("user_id"),
                kind,
                session.get("user_id"),
                notes,
                inspector_name,
                inspector_signature,
                witness_name,
                witness_signature,
            ),
        )
        check_id = cur.fetchone()[0]

        if kind == CONDITION:
            for item_id, state_id in answers.items():
                cur.execute(
                    "INSERT INTO dbo.check_condition_results (check_id, condition_item_id, state_id) VALUES (?, ?, ?)",
                    (check_id, item_id, state_id),
                )
            for item_type_id, (qty, note) in counts.items():
                cur.execute(
                    """
                    INSERT INTO dbo.check_inventory_results
                        (check_id, item_type_id, expected_qty, actual_qty, note)
                    SELECT ?, ?, expected_qty, ?, ?
                    FROM dbo.location_inventory
                    WHERE location_id = ? AND item_type_id = ?
                    """,
                    (check_id, item_type_id, qty, note, room["location_id"], item_type_id),
                )
        else:
            for item_id, (result, note) in answers.items():
                cur.execute(
                    "INSERT INTO dbo.inspection_results (check_id, inspection_item_id, result, note) VALUES (?, ?, ?, ?)",
                    (check_id, item_id, result, note),
                )
            for item_type_id, (qty, note) in counts.items():
                cur.execute(
                    """
                    INSERT INTO dbo.check_inventory_results
                        (check_id, item_type_id, expected_qty, actual_qty, note)
                    SELECT ?, ?, expected_qty, ?, ?
                    FROM dbo.location_inventory
                    WHERE location_id = ? AND item_type_id = ?
                    """,
                    (check_id, item_type_id, qty, note, room["location_id"], item_type_id),
                )
            # every failed line becomes a maintenance ticket
            for it in failed:
                _, note = answers[it["id"]]
                cur.execute(
                    "INSERT INTO dbo.tickets "
                    "(location_id, title, description, status, created_at, reported_by, created_by) "
                    "VALUES (?, ?, ?, 'OPEN', SYSUTCDATETIME(), ?, ?)",
                    (
                        room["location_id"],
                        f"Inspection failed: {it['name']}"[:200],
                        note,
                        session.get("user_id"),
                        session.get("user_id"),
                    ),
                )

    audit("check_submitted", "check", f"{kind} room {room['code']} check_id {check_id}")
    flash(f"{LABELS[kind]} saved for room {room['code']}."
          + (f" {len(failed)} maintenance ticket(s) created." if kind == INSPECTION and failed else ""), "ok")
    return redirect(url_for("checks.check_report", check_id=check_id))


@checks.route("/checks/<int:check_id>/report")
@login_required
def check_report(check_id: int):
    check, answers, inventory, label = _load_check_report(check_id)
    if check is None or (
        session.get("role") != "ADMIN"
        and check["submitted_by"] != session.get("user_id")
    ):
        abort(404)
    return render_template(
        "check_report.html",
        check=check,
        answers=answers,
        inventory=inventory,
        label=label,
    )


def _load_check_report(check_id: int):
    check = query_one(
        """
        SELECT c.check_id, c.location_id, c.check_type, c.submitted_at, c.notes,
               c.submitted_by, c.inspector_name, c.inspector_signature,
               c.witness_name, c.witness_signature,
               l.code AS room_code, l.name AS room_name,
               s.name AS section_name, f.level_name, u.full_name AS submitted_by_name
        FROM dbo.checks c
        JOIN dbo.locations l ON l.location_id = c.location_id
        JOIN dbo.floors f ON f.floor_id = l.floor_id
        JOIN dbo.sections s ON s.section_id = f.section_id
        LEFT JOIN dbo.users u ON u.user_id = c.submitted_by
        WHERE c.check_id = ? AND c.status = 'SUBMITTED'
        """,
        (check_id,),
    )
    if check is None:
        return None, [], [], None

    if check["check_type"] == CONDITION:
        answers = query_all(
            """
            SELECT ci.name AS item, cs.name AS result, r.note
            FROM dbo.check_condition_results r
            JOIN dbo.condition_items ci ON ci.condition_item_id = r.condition_item_id
            JOIN dbo.condition_states cs ON cs.state_id = r.state_id
            WHERE r.check_id = ?
            ORDER BY ci.sort_order, ci.name
            """,
            (check_id,),
        )
    else:
        answers = query_all(
            """
            SELECT ii.category, ii.name AS item, r.result, r.note
            FROM dbo.inspection_results r
            JOIN dbo.inspection_items ii ON ii.inspection_item_id = r.inspection_item_id
            WHERE r.check_id = ?
            ORDER BY ii.sort_order, ii.name
            """,
            (check_id,),
        )
    inventory = query_all(
        """
        SELECT it.name AS item, it.description, r.expected_qty AS expected,
               r.actual_qty AS actual, r.note
        FROM dbo.check_inventory_results r
        JOIN dbo.item_types it ON it.item_type_id = r.item_type_id
        WHERE r.check_id = ?
        ORDER BY it.name
        """,
        (check_id,),
    )
    check["inspector_signature_data"] = (
        base64.b64encode(check["inspector_signature"]).decode("ascii")
        if check["inspector_signature"] else None
    )
    check["witness_signature_data"] = (
        base64.b64encode(check["witness_signature"]).decode("ascii")
        if check["witness_signature"] else None
    )
    return check, answers, inventory, LABELS.get(check["check_type"], check["check_type"])


def _pdf_text(value) -> str:
    text = str(value if value is not None else "-")
    text = "".join(char if char >= " " or char in "\n\t" else " " for char in text)
    return escape(text.encode("latin-1", "replace").decode("latin-1")).replace("\n", "<br/>")


def _check_pdf(check, answers, inventory, label) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    output = io.BytesIO()
    document = SimpleDocTemplate(
        output,
        pagesize=A4,
        rightMargin=16 * mm,
        leftMargin=16 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=f"{label} - Room {check['room_code']}",
        author="HVR Maintenance",
    )
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(
        name="ReportTitle", parent=styles["Title"], alignment=TA_CENTER,
        textColor=colors.HexColor("#183153"), fontSize=18, leading=22, spaceAfter=4,
    ))
    styles.add(ParagraphStyle(
        name="ReportMeta", parent=styles["BodyText"], fontSize=9, leading=13,
        textColor=colors.HexColor("#334155"),
    ))
    styles.add(ParagraphStyle(
        name="ReportCell", parent=styles["BodyText"], fontSize=8, leading=10,
    ))
    styles.add(ParagraphStyle(
        name="ReportHeading", parent=styles["Heading2"], fontSize=12,
        leading=15, textColor=colors.HexColor("#183153"), spaceBefore=12, spaceAfter=6,
    ))

    def cell(value):
        return Paragraph(_pdf_text(value), styles["ReportCell"])

    story = [
        Paragraph("HVR Maintenance", styles["ReportTitle"]),
        Paragraph(_pdf_text(f"{label} report - Check #{check['check_id']}"), styles["ReportMeta"]),
        Spacer(1, 8),
    ]
    submitted = check["submitted_at"].strftime("%Y-%m-%d %H:%M UTC")
    metadata = [
        [cell("Room"), cell(check["room_name"] or f"Room {check['room_code']}"),
         cell("Room code"), cell(check["room_code"])],
        [cell("Section / floor"), cell(f"{check['section_name']} / {check['level_name']}"),
         cell("Submitted"), cell(submitted)],
        [cell("Staff" if check["check_type"] == INSPECTION else "Inspector"),
         cell(check["inspector_name"]),
         cell("Account"), cell(check["submitted_by_name"])],
    ]
    if check["witness_name"]:
        signer_label = "Student" if check["check_type"] == INSPECTION else "Second signatory"
        metadata.append([cell(signer_label), cell(check["witness_name"]), "", ""])
    story.extend([
        Table(metadata, colWidths=[25 * mm, 60 * mm, 25 * mm, 64 * mm]),
        Paragraph("Inspection results" if check["check_type"] == INSPECTION else "Condition results", styles["ReportHeading"]),
    ])
    headers = (["Category", "Item", "Result", "Comment"]
               if check["check_type"] == INSPECTION
               else ["Item", "Result", "Comment"])
    result_rows = [[cell(header) for header in headers]]
    for answer in answers:
        row = []
        if check["check_type"] == INSPECTION:
            row.append(cell(answer.get("category")))
        row.extend([cell(answer.get("item")), cell(answer.get("result")), cell(answer.get("note"))])
        result_rows.append(row)
    if len(result_rows) == 1:
        result_rows.append([cell("No results recorded.")] + [cell("") for _ in headers[1:]])
    result_widths = ([31 * mm, 52 * mm, 31 * mm, 60 * mm]
                     if check["check_type"] == INSPECTION
                     else [65 * mm, 39 * mm, 70 * mm])
    story.append(Table(result_rows, colWidths=result_widths, repeatRows=1))
    story.append(Paragraph("Room inventory", styles["ReportHeading"]))
    inventory_rows = [[cell(text) for text in ("Item", "Description", "Expected", "Counted", "Comment")]]
    for item in inventory:
        inventory_rows.append([
            cell(item["item"]), cell(item["description"]), cell(item["expected"]),
            cell(item["actual"]), cell(item["note"]),
        ])
    if len(inventory_rows) == 1:
        inventory_rows.append([cell("No assigned inventory.")] + [cell("") for _ in range(4)])
    story.append(Table(
        inventory_rows,
        colWidths=[31 * mm, 47 * mm, 22 * mm, 22 * mm, 52 * mm],
        repeatRows=1,
    ))
    if check["notes"]:
        story.extend([
            Paragraph("Additional notes", styles["ReportHeading"]),
            Paragraph(_pdf_text(check["notes"]), styles["ReportMeta"]),
        ])

    signature_cells = []
    witness_label = "Student" if check["check_type"] == INSPECTION else "Second signatory"
    for title, name, image_data in (
        (
            "Staff" if check["check_type"] == INSPECTION else "Inspector",
            check["inspector_name"],
            check["inspector_signature"],
        ),
        (witness_label, check["witness_name"], check["witness_signature"]),
    ):
        if not name and not image_data:
            continue
        signature = Paragraph(f"<b>{_pdf_text(title)}: {_pdf_text(name)}</b>", styles["ReportCell"])
        if image_data:
            signature_image = Image(io.BytesIO(image_data), width=70 * mm, height=22 * mm, kind="proportional")
            signature_cells.append([signature, signature_image])
        else:
            signature_cells.append([signature, ""])
    if signature_cells:
        story.append(Paragraph("Signatures", styles["ReportHeading"]))
        story.append(Table(signature_cells, colWidths=[85 * mm, 85 * mm]))

    document.build(story)
    return output.getvalue()


@checks.route("/checks/<int:check_id>/download.pdf")
@login_required
def download_check_report(check_id: int):
    check, answers, inventory, label = _load_check_report(check_id)
    if check is None or (
        session.get("role") != "ADMIN"
        and check["submitted_by"] != session.get("user_id")
    ):
        abort(404)
    filename_room = re.sub(r"[^A-Za-z0-9_.-]", "_", check["room_code"])
    filename_type = "inspection" if check["check_type"] == INSPECTION else "condition-check"
    response = Response(_check_pdf(check, answers, inventory, label), mimetype="application/pdf")
    response.headers["Content-Disposition"] = (
        f'attachment; filename="room-{filename_room}-{filename_type}-{check_id}.pdf"'
    )
    audit("check_download", "check", f"check_id {check_id}")
    return response


@checks.route("/room/<code>/report", methods=["GET", "POST"])
@login_required
def report_problem(code: str):
    room = get_room(code)
    error = None
    if request.method == "POST":
        if not _csrf_ok():
            abort(400)
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()[:1000] or None
        if not title:
            error = "Please describe the problem in a few words."
        elif len(title) > 200:
            error = "The title is too long (200 characters at most)."
        else:
            from app.db import execute
            execute(
                "INSERT INTO dbo.tickets "
                "(location_id, title, description, status, created_at, reported_by, created_by) "
                "VALUES (?, ?, ?, 'OPEN', SYSUTCDATETIME(), ?, ?)",
                (
                    room["location_id"],
                    title,
                    description,
                    session.get("user_id"),
                    session.get("user_id"),
                ),
            )
            audit("ticket_created", "ticket", f"room {room['code']}: {title[:80]}")
            flash(f"Problem reported for room {room['code']}.", "ok")
            return redirect(url_for("dashboard.index", room=room["code"]))
    return render_template("report_form.html", room=room, error=error, form=request.form), (400 if error else 200)


# ---------------------------------------------------------------- schedule

@checks.route("/schedule")
@roles_required("ADMIN")
def schedule():
    rows, cond, insp = compliance_rows()
    section = request.args.get("section", "")
    sections = sorted({r["section_name"] for r in rows})
    if section:
        rows = [r for r in rows if r["section_name"] == section]
    total = len(rows)
    return render_template(
        "schedule.html",
        rows=rows,
        cond=cond,
        insp=insp,
        total=total,
        cond_done=sum(1 for r in rows if r["condition_done"]),
        insp_done=sum(1 for r in rows if r["inspection_done"]),
        sections=sections,
        section=section,
    )
