import base64
import io
import json
import re
import uuid
from xml.sax.saxutils import escape

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)

from app.compliance import compliance_rows
from app.db import DB_INTEGRITY_ERROR_TYPES, query_all, query_one, transaction
from app.helpers import audit, get_room
from app.periods import CONDITION, INSPECTION, LABELS, period, today_utc
from app.periods import format_sast
from app.services.check_image_service import (
    MAX_CHECK_IMAGES,
    CheckImageStorageError,
    CheckImageValidationError,
    create_check_image_upload,
    delete_stored_check_images,
    local_image_path,
    prepare_check_images,
    register_uploaded_check_images,
    store_check_images,
)
from app.services.storage_service import (
    StorageServiceError,
    create_signed_read_url,
    storage_configured,
)
from app.signatures import signature_bytes
from app.routes.auth import _csrf_ok, login_required, roles_required

checks = Blueprint("checks", __name__)

KINDS = {"condition": CONDITION, "inspection": INSPECTION}
MAX_QTY = 100000
PENDING_IMAGE_UPLOADS_SESSION_KEY = "_pending_check_image_uploads"


def _submission_ids() -> tuple[str | None, str | None]:
    sent_user_id = request.form.get("offline_user_id", "").strip()
    if sent_user_id and sent_user_id != str(session.get("user_id")):
        abort(403)

    raw_submission_id = request.form.get("offline_submission_id", "").strip()
    submission_id = None
    if raw_submission_id:
        try:
            submission_id = str(uuid.UUID(raw_submission_id))
        except ValueError:
            abort(400)

    raw_draft_id = request.form.get("offline_draft_id", "").strip()
    try:
        draft_id = str(uuid.UUID(raw_draft_id)) if raw_draft_id else None
    except ValueError:
        draft_id = None
    return submission_id, draft_id


def _discard_uploaded_images(images: list[dict]) -> None:
    if not images:
        return
    try:
        delete_stored_check_images(images)
    except CheckImageStorageError:
        current_app.logger.exception("Could not clean up check images after a failed submission")


def _pending_image_paths(group_id: str) -> tuple[str, list[str]]:
    try:
        group = uuid.UUID(group_id).hex
    except ValueError as exc:
        raise CheckImageValidationError("The check photo upload session is invalid.") from exc
    pending = session.get(PENDING_IMAGE_UPLOADS_SESSION_KEY, {})
    if not isinstance(pending, dict):
        pending = {}
    paths = pending.get(group, [])
    if not isinstance(paths, list):
        paths = []
    return group, paths


def _clear_pending_image_uploads(group_id: str) -> None:
    try:
        group, paths = _pending_image_paths(group_id)
    except CheckImageValidationError:
        return
    images = [
        {"storage_provider": "supabase", "storage_path": path}
        for path in paths
        if isinstance(path, str) and re.fullmatch(rf"{group}/[0-9a-f]{{32}}\.jpg", path)
    ]
    _discard_uploaded_images(images)
    pending = session.get(PENDING_IMAGE_UPLOADS_SESSION_KEY, {})
    if isinstance(pending, dict):
        pending.pop(group, None)
        session[PENDING_IMAGE_UPLOADS_SESSION_KEY] = pending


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


@checks.post("/checks/images/upload-url")
@login_required
def create_check_image_upload_url():
    if not _csrf_ok():
        abort(400)
    if not storage_configured() or not current_app.config.get("SUPABASE_ANON_KEY"):
        return jsonify(enabled=False)

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Choose your photos again and try the upload."), 400
    raw_group = str(data.get("submission_id", ""))
    try:
        group = uuid.UUID(raw_group).hex
        _, issued_paths = _pending_image_paths(raw_group)
        image_index = data.get("image_index")
        if (
            not isinstance(image_index, int)
            or isinstance(image_index, bool)
            or image_index < 0
            or image_index >= MAX_CHECK_IMAGES
            or image_index > len(issued_paths)
        ):
            return jsonify(
                error="The photo upload position is invalid. Choose your photos again."
            ), 400
        if image_index == len(issued_paths) and len(issued_paths) >= MAX_CHECK_IMAGES:
            return jsonify(
                error=f"Attach no more than {MAX_CHECK_IMAGES} photos to one check."
            ), 400
        existing_path = issued_paths[image_index] if image_index < len(issued_paths) else None
        upload = create_check_image_upload(raw_group, existing_path=existing_path)
    except (ValueError, CheckImageValidationError) as exc:
        return jsonify(error=str(exc)), 400
    except CheckImageStorageError:
        current_app.logger.exception("Could not prepare a signed check photo upload")
        return jsonify(error="Photo storage is temporarily unavailable. Try again shortly."), 503

    pending = session.get(PENDING_IMAGE_UPLOADS_SESSION_KEY, {})
    if not isinstance(pending, dict):
        pending = {}
    if len(issued_paths) == image_index:
        issued_paths = [*issued_paths, upload["storage_path"]]
    else:
        issued_paths = [
            *issued_paths[:image_index],
            upload["storage_path"],
            *issued_paths[image_index + 1 :],
        ]
    pending[group] = issued_paths
    session[PENDING_IMAGE_UPLOADS_SESSION_KEY] = pending
    return jsonify(
        enabled=True,
        upsert=existing_path is not None,
        api_key=current_app.config["SUPABASE_ANON_KEY"],
        **upload,
    )


@checks.route("/room/<code>/check", methods=["GET", "POST"])
@login_required
def check_form(code: str):
    room = get_room(code)
    kind_key = request.values.get("type", "condition").lower()
    if kind_key not in KINDS:
        abort(404)
    kind = KINDS[kind_key]
    per = period(kind)

    offline_id, draft_id = None, None
    if request.method == "POST":
        if not _csrf_ok():
            abort(400)
        offline_id, draft_id = _submission_ids()
        if offline_id:
            existing = query_one(
                "SELECT check_id, submitted_by FROM dbo.checks WHERE offline_submission_id = ?",
                (offline_id,),
            )
            if existing:
                if str(existing["submitted_by"]) != str(session.get("user_id")):
                    abort(403)
                return redirect(
                    url_for(
                        "checks.check_report",
                        check_id=existing["check_id"],
                        completed=draft_id or offline_id,
                    )
                )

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
        if offline_id and request.form.get("check_image_paths"):
            _clear_pending_image_uploads(offline_id)
        return render_template("check_form.html", **ctx), 400

    try:
        submitted_paths = request.form.get("check_image_paths", "")
        direct_upload_submission = bool(submitted_paths)
        if submitted_paths:
            if not offline_id:
                raise CheckImageValidationError("The check photo upload session is invalid.")
            try:
                paths = json.loads(submitted_paths)
            except json.JSONDecodeError as exc:
                raise CheckImageValidationError("The submitted photo list is invalid.") from exc
            if not isinstance(paths, list) or any(not isinstance(path, str) for path in paths):
                raise CheckImageValidationError("The submitted photo list is invalid.")
            _, issued_paths = _pending_image_paths(offline_id)
            if any(path not in issued_paths for path in paths) or len(set(paths)) != len(paths):
                raise CheckImageValidationError(
                    "One or more photo uploads do not match this check."
                )
            stored_images = register_uploaded_check_images(offline_id, paths)
        else:
            prepared_images = prepare_check_images(
                request.files.getlist("check_images") + request.files.getlist("check_images_camera")
            )
            stored_images = store_check_images(
                offline_id or str(uuid.uuid4()),
                prepared_images,
            )
    except CheckImageValidationError as exc:
        ctx["errors"] = str(exc)
        if offline_id and request.form.get("check_image_paths"):
            _clear_pending_image_uploads(offline_id)
        return render_template("check_form.html", **ctx), 400
    except CheckImageStorageError as exc:
        current_app.logger.exception("Check image storage failed")
        ctx["errors"] = str(exc)
        return render_template("check_form.html", **ctx), 503

    try:
        with transaction() as cur:
            cur.execute(
                """
                INSERT INTO dbo.checks (
                    location_id, checked_by, check_type, status, submitted_at,
                    submitted_by, notes, inspector_name, inspector_signature,
                    witness_name, witness_signature, offline_submission_id
                )
                OUTPUT INSERTED.check_id
                VALUES (?, ?, ?, 'SUBMITTED', SYSUTCDATETIME(), ?, ?, ?, ?, ?, ?, ?)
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
                    offline_id,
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
                        "(location_id, check_id, title, description, status, created_at, reported_by, created_by) "
                        "SELECT ?, ?, ?, ?, 'OPEN', SYSUTCDATETIME(), ?, ? "
                        "WHERE NOT EXISTS (SELECT 1 FROM dbo.tickets "
                        "WHERE location_id = ? AND title = ? AND status IN ('OPEN', 'IN_PROGRESS'))",
                        (
                            room["location_id"],
                            check_id,
                            f"Inspection failed: {it['name']}"[:150],
                            note,
                            session.get("user_id"),
                            session.get("user_id"),
                            room["location_id"],
                            f"Inspection failed: {it['name']}"[:150],
                        ),
                    )
            for image in stored_images:
                cur.execute(
                    """
                    INSERT INTO dbo.check_images
                        (check_id, storage_provider, storage_path, file_name,
                         content_type, size_bytes)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        check_id,
                        image["storage_provider"],
                        image["storage_path"],
                        image["file_name"],
                        image["content_type"],
                        image["size_bytes"],
                    ),
                )
    except DB_INTEGRITY_ERROR_TYPES:
        _discard_uploaded_images(stored_images)
        if offline_id:
            if direct_upload_submission:
                _clear_pending_image_uploads(offline_id)
            existing = query_one(
                "SELECT check_id, submitted_by FROM dbo.checks WHERE offline_submission_id = ?",
                (offline_id,),
            )
            if existing and str(existing["submitted_by"]) == str(session.get("user_id")):
                return redirect(
                    url_for(
                        "checks.check_report",
                        check_id=existing["check_id"],
                        completed=draft_id or offline_id,
                    )
                )
        raise
    except Exception:
        if not direct_upload_submission:
            _discard_uploaded_images(stored_images)
        raise

    if direct_upload_submission and offline_id:
        pending = session.get(PENDING_IMAGE_UPLOADS_SESSION_KEY, {})
        if isinstance(pending, dict):
            group = uuid.UUID(offline_id).hex
            unused_paths = [
                path
                for path in pending.get(group, [])
                if path not in {image["storage_path"] for image in stored_images}
            ]
            _discard_uploaded_images(
                [
                    {"storage_provider": "supabase", "storage_path": path}
                    for path in unused_paths
                    if isinstance(path, str)
                ]
            )
            pending.pop(group, None)
            session[PENDING_IMAGE_UPLOADS_SESSION_KEY] = pending

    audit("check_submitted", "check", f"{kind} room {room['code']} check_id {check_id}")
    flash(
        f"{LABELS[kind]} saved for room {room['code']}."
        + (
            f" {len(failed)} maintenance ticket(s) created."
            if kind == INSPECTION and failed
            else ""
        ),
        "ok",
    )
    return redirect(
        url_for(
            "checks.check_report",
            check_id=check_id,
            **({"completed": draft_id} if draft_id else {}),
        )
    )


@checks.route("/checks/<int:check_id>/images/<int:image_id>")
@login_required
def check_image(check_id: int, image_id: int):
    image = query_one(
        """
        SELECT i.storage_provider, i.storage_path, i.file_name, i.content_type,
               c.submitted_by
        FROM dbo.check_images i
        JOIN dbo.checks c ON c.check_id = i.check_id
        WHERE i.check_id = ? AND i.image_id = ? AND c.status = 'SUBMITTED'
        """,
        (check_id, image_id),
    )
    if image is None or (
        session.get("role") != "ADMIN" and str(image["submitted_by"]) != str(session.get("user_id"))
    ):
        abort(404)

    if image["storage_provider"] == "supabase":
        try:
            signed_url = create_signed_read_url(
                current_app.config["SUPABASE_CHECK_IMAGES_BUCKET"],
                image["storage_path"],
            )
        except StorageServiceError:
            current_app.logger.exception("Could not create a private check photo link")
            abort(503, description="This photo is temporarily unavailable. Try again shortly.")
        return redirect(signed_url, code=302)
    if image["storage_provider"] != "local":
        abort(503, description="This photo is not stored in a supported image store.")

    try:
        path = local_image_path(image["storage_path"])
    except CheckImageStorageError:
        current_app.logger.exception("Stored check image path is invalid")
        abort(404)
    if not path.is_file():
        abort(404)
    response = send_file(path, mimetype=image["content_type"], conditional=True)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@checks.route("/checks/<int:check_id>/report")
@login_required
def check_report(check_id: int):
    check, answers, inventory, label, images = _load_check_report(check_id)
    if check is None or (
        session.get("role") != "ADMIN" and check["submitted_by"] != session.get("user_id")
    ):
        abort(404)
    return render_template(
        "check_report.html",
        check=check,
        answers=answers,
        inventory=inventory,
        label=label,
        images=images,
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
        return None, [], [], None, []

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
    images = query_all(
        """
        SELECT image_id, file_name, content_type
        FROM dbo.check_images
        WHERE check_id = ?
        ORDER BY image_id
        """,
        (check_id,),
    )
    check["inspector_signature_data"] = (
        base64.b64encode(check["inspector_signature"]).decode("ascii")
        if check["inspector_signature"]
        else None
    )
    check["witness_signature_data"] = (
        base64.b64encode(check["witness_signature"]).decode("ascii")
        if check["witness_signature"]
        else None
    )
    return (
        check,
        answers,
        inventory,
        LABELS.get(check["check_type"], check["check_type"]),
        images,
    )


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
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table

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
    styles.add(
        ParagraphStyle(
            name="ReportTitle",
            parent=styles["Title"],
            alignment=TA_CENTER,
            textColor=colors.HexColor("#183153"),
            fontSize=18,
            leading=22,
            spaceAfter=4,
        )
    )
    styles.add(
        ParagraphStyle(
            name="ReportMeta",
            parent=styles["BodyText"],
            fontSize=9,
            leading=13,
            textColor=colors.HexColor("#334155"),
        )
    )
    styles.add(
        ParagraphStyle(
            name="ReportCell",
            parent=styles["BodyText"],
            fontSize=8,
            leading=10,
        )
    )
    styles.add(
        ParagraphStyle(
            name="ReportHeading",
            parent=styles["Heading2"],
            fontSize=12,
            leading=15,
            textColor=colors.HexColor("#183153"),
            spaceBefore=12,
            spaceAfter=6,
        )
    )

    def cell(value):
        return Paragraph(_pdf_text(value), styles["ReportCell"])

    story = [
        Paragraph("HVR Maintenance", styles["ReportTitle"]),
        Paragraph(_pdf_text(f"{label} report - Check #{check['check_id']}"), styles["ReportMeta"]),
        Spacer(1, 8),
    ]
    submitted = format_sast(check["submitted_at"], "%Y-%m-%d %H:%M SAST")
    metadata = [
        [
            cell("Room"),
            cell(check["room_name"] or f"Room {check['room_code']}"),
            cell("Room code"),
            cell(check["room_code"]),
        ],
        [
            cell("Section / floor"),
            cell(f"{check['section_name']} / {check['level_name']}"),
            cell("Submitted"),
            cell(submitted),
        ],
        [
            cell("Staff" if check["check_type"] == INSPECTION else "Inspector"),
            cell(check["inspector_name"]),
            cell("Account"),
            cell(check["submitted_by_name"]),
        ],
    ]
    if check["witness_name"]:
        signer_label = "Student" if check["check_type"] == INSPECTION else "Second signatory"
        metadata.append([cell(signer_label), cell(check["witness_name"]), "", ""])
    story.extend(
        [
            Table(metadata, colWidths=[25 * mm, 60 * mm, 25 * mm, 64 * mm]),
            Paragraph(
                "Inspection results" if check["check_type"] == INSPECTION else "Condition results",
                styles["ReportHeading"],
            ),
        ]
    )
    headers = (
        ["Category", "Item", "Result", "Comment"]
        if check["check_type"] == INSPECTION
        else ["Item", "Result", "Comment"]
    )
    result_rows = [[cell(header) for header in headers]]
    for answer in answers:
        row = []
        if check["check_type"] == INSPECTION:
            row.append(cell(answer.get("category")))
        row.extend([cell(answer.get("item")), cell(answer.get("result")), cell(answer.get("note"))])
        result_rows.append(row)
    if len(result_rows) == 1:
        result_rows.append([cell("No results recorded.")] + [cell("") for _ in headers[1:]])
    result_widths = (
        [31 * mm, 52 * mm, 31 * mm, 60 * mm]
        if check["check_type"] == INSPECTION
        else [65 * mm, 39 * mm, 70 * mm]
    )
    story.append(Table(result_rows, colWidths=result_widths, repeatRows=1))
    story.append(Paragraph("Room inventory", styles["ReportHeading"]))
    inventory_rows = [
        [cell(text) for text in ("Item", "Description", "Expected", "Counted", "Comment")]
    ]
    for item in inventory:
        inventory_rows.append(
            [
                cell(item["item"]),
                cell(item["description"]),
                cell(item["expected"]),
                cell(item["actual"]),
                cell(item["note"]),
            ]
        )
    if len(inventory_rows) == 1:
        inventory_rows.append([cell("No assigned inventory.")] + [cell("") for _ in range(4)])
    story.append(
        Table(
            inventory_rows,
            colWidths=[31 * mm, 47 * mm, 22 * mm, 22 * mm, 52 * mm],
            repeatRows=1,
        )
    )
    if check["notes"]:
        story.extend(
            [
                Paragraph("Additional notes", styles["ReportHeading"]),
                Paragraph(_pdf_text(check["notes"]), styles["ReportMeta"]),
            ]
        )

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
            signature_image = Image(
                io.BytesIO(image_data), width=70 * mm, height=22 * mm, kind="proportional"
            )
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
    check, answers, inventory, label, _images = _load_check_report(check_id)
    if check is None or (
        session.get("role") != "ADMIN" and check["submitted_by"] != session.get("user_id")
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
        offline_id, draft_id = _submission_ids()
        if offline_id:
            existing = query_one(
                "SELECT ticket_id, created_by FROM dbo.tickets WHERE offline_submission_id = ?",
                (offline_id,),
            )
            if existing:
                if str(existing["created_by"]) != str(session.get("user_id")):
                    abort(403)
                return redirect(
                    url_for(
                        "dashboard.index",
                        room=room["code"],
                        completed=draft_id or offline_id,
                    )
                )
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()[:1000] or None
        if not title:
            error = "Please describe the problem in a few words."
        elif len(title) > 150:
            error = "The title is too long (150 characters at most)."
        else:
            try:
                with transaction() as cur:
                    cur.execute(
                        "INSERT INTO dbo.tickets "
                        "(location_id, title, description, status, created_at, reported_by, created_by, "
                        "offline_submission_id) "
                        "VALUES (?, ?, ?, 'OPEN', SYSUTCDATETIME(), ?, ?, ?)",
                        (
                            room["location_id"],
                            title,
                            description,
                            session.get("user_id"),
                            session.get("user_id"),
                            offline_id,
                        ),
                    )
            except DB_INTEGRITY_ERROR_TYPES:
                if offline_id:
                    existing = query_one(
                        "SELECT ticket_id, created_by FROM dbo.tickets WHERE offline_submission_id = ?",
                        (offline_id,),
                    )
                    if existing and str(existing["created_by"]) == str(session.get("user_id")):
                        return redirect(
                            url_for(
                                "dashboard.index",
                                room=room["code"],
                                completed=draft_id or offline_id,
                            )
                        )
                raise
            audit("ticket_created", "ticket", f"room {room['code']}: {title[:80]}")
            flash(f"Problem reported for room {room['code']}.", "ok")
            return redirect(
                url_for(
                    "dashboard.index",
                    room=room["code"],
                    **({"completed": draft_id} if draft_id else {}),
                )
            )
    return render_template("report_form.html", room=room, error=error, form=request.form), (
        400 if error else 200
    )


# ---------------------------------------------------------------- schedule


@checks.route("/schedule")
@roles_required("ADMIN")
def schedule():
    rows, cond, insp = compliance_rows()
    section = request.args.get("section", "")
    show = request.args.get("show", "")
    if show != "pending":
        show = ""
    sections = sorted({r["section_name"] for r in rows})
    if section:
        rows = [r for r in rows if r["section_name"] == section]
    total = len(rows)
    cond_done = sum(1 for r in rows if r["condition_done"])
    insp_done = sum(1 for r in rows if r["inspection_done"])
    if show == "pending":
        rows = [r for r in rows if not r["condition_done"] or not r["inspection_done"]]
    return render_template(
        "schedule.html",
        rows=rows,
        cond=cond,
        insp=insp,
        total=total,
        cond_done=cond_done,
        insp_done=insp_done,
        sections=sections,
        section=section,
        show=show,
    )
