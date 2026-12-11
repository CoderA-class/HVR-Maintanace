import csv
import io

from flask import (
    Blueprint,
    Response,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from app.db import DB_INTEGRITY_ERROR_TYPES, execute, query_all, query_one, transaction
from app.helpers import audit, get_room
from app.routes.auth import _csrf_ok, roles_required

inventory = Blueprint("inventory", __name__)


def _csv_cell(value):
    if isinstance(value, str) and value.lstrip()[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


@inventory.route("/inventory")
@roles_required("ADMIN")
def overview():
    items = query_all(
        """
        SELECT it.item_type_id AS id, it.name, it.description, it.is_active,
               COUNT(DISTINCT CASE WHEN l.is_active = 1 THEN li.location_id END) AS rooms_used
        FROM dbo.item_types it
        LEFT JOIN dbo.location_inventory li ON li.item_type_id = it.item_type_id
        LEFT JOIN dbo.locations l ON l.location_id = li.location_id
        GROUP BY it.item_type_id, it.name, it.description, it.is_active
        ORDER BY it.is_active DESC, it.name
        """
    )
    rooms = query_all(
        """
        SELECT l.location_id AS id, l.code, COALESCE(l.name, l.code) AS name,
               s.name AS section_name, f.level_name
        FROM dbo.locations l
        JOIN dbo.floors f ON f.floor_id = l.floor_id
        JOIN dbo.sections s ON s.section_id = f.section_id
        WHERE l.is_active = 1
        ORDER BY s.sort_order, f.sort_order, l.code
        """
    )
    discrepancies = query_all(
        """
        SELECT l.code AS room_code, COALESCE(l.name, l.code) AS room_name,
               s.name AS section_name, f.level_name, it.item_type_id AS item_id,
               it.name AS item_name, li.expected_qty AS expected,
               latest_result.actual_qty AS actual
        FROM dbo.location_inventory li
        JOIN dbo.locations l ON l.location_id = li.location_id AND l.is_active = 1
        JOIN dbo.floors f ON f.floor_id = l.floor_id
        JOIN dbo.sections s ON s.section_id = f.section_id
        JOIN dbo.item_types it ON it.item_type_id = li.item_type_id
        LEFT JOIN (
            SELECT location_id, item_type_id, check_id
            FROM (
                SELECT c.location_id, cir.item_type_id, c.check_id,
                       ROW_NUMBER() OVER (PARTITION BY c.location_id, cir.item_type_id ORDER BY c.submitted_at DESC, c.check_id DESC) AS row_number
                FROM dbo.check_inventory_results cir
                JOIN dbo.checks c ON c.check_id = cir.check_id
                WHERE c.status = 'SUBMITTED'
            ) ranked_checks
            WHERE row_number = 1
        ) latest_check ON latest_check.location_id = l.location_id
                      AND latest_check.item_type_id = it.item_type_id
        LEFT JOIN dbo.check_inventory_results latest_result
               ON latest_result.check_id = latest_check.check_id
              AND latest_result.item_type_id = it.item_type_id
        ORDER BY s.name, f.level_name, l.code, it.name
        """
    )
    categories = sorted({row["section_name"] for row in discrepancies if row.get("section_name")})
    floors = sorted({row["level_name"] for row in discrepancies if row.get("level_name")})
    return render_template(
        "inventory.html",
        items=items,
        rooms=rooms,
        discrepancies=discrepancies,
        categories=categories,
        floors=floors,
    )


@inventory.route("/inventory/export.csv")
@roles_required("ADMIN")
def export_inventory():
    rows = query_all(
        """
        SELECT l.code AS room_code, COALESCE(l.name, l.code) AS room_name,
               s.name AS section_name, f.level_name, it.name AS item_name,
               li.expected_qty AS expected, latest_result.actual_qty AS actual
        FROM dbo.location_inventory li
        JOIN dbo.locations l ON l.location_id = li.location_id AND l.is_active = 1
        JOIN dbo.floors f ON f.floor_id = l.floor_id
        JOIN dbo.sections s ON s.section_id = f.section_id
        JOIN dbo.item_types it ON it.item_type_id = li.item_type_id
        LEFT JOIN (
            SELECT location_id, item_type_id, check_id
            FROM (
                SELECT c.location_id, cir.item_type_id, c.check_id,
                       ROW_NUMBER() OVER (PARTITION BY c.location_id, cir.item_type_id ORDER BY c.submitted_at DESC, c.check_id DESC) AS row_number
                FROM dbo.check_inventory_results cir
                JOIN dbo.checks c ON c.check_id = cir.check_id
                WHERE c.status = 'SUBMITTED'
            ) ranked_checks
            WHERE row_number = 1
        ) latest_check ON latest_check.location_id = l.location_id
                      AND latest_check.item_type_id = it.item_type_id
        LEFT JOIN dbo.check_inventory_results latest_result
               ON latest_result.check_id = latest_check.check_id
              AND latest_result.item_type_id = it.item_type_id
        ORDER BY s.name, f.level_name, l.code, it.name
        """
    )
    section = request.args.get("section", "")
    floor = request.args.get("floor", "")
    problems_only = request.args.get("problems") == "1"
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        ["Room", "Room name", "Section", "Floor", "Item", "Expected", "Last counted", "Difference"]
    )
    for row in rows:
        if section and row["section_name"] != section:
            continue
        if floor and row["level_name"] != floor:
            continue
        difference = row["actual"] - row["expected"] if row["actual"] is not None else ""
        if problems_only and difference in (0, ""):
            continue
        writer.writerow(
            _csv_cell(value)
            for value in [
                row["room_code"],
                row["room_name"],
                row["section_name"],
                row["level_name"],
                row["item_name"],
                row["expected"],
                row["actual"] if row["actual"] is not None else "Never counted",
                difference,
            ]
        )
    return Response(
        "\ufeff" + output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": 'attachment; filename="hvr-inventory-overview.csv"'},
    )


@inventory.route("/inventory/catalogue.csv")
@roles_required("ADMIN")
def export_catalogue():
    rows = query_all("SELECT name, description, is_active FROM dbo.item_types ORDER BY name")
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["name", "description", "active"])
    writer.writerows(
        [_csv_cell(row["name"]), _csv_cell(row["description"] or ""), row["is_active"]]
        for row in rows
    )
    return Response(
        "\ufeff" + output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": 'attachment; filename="hvr-inventory-catalogue.csv"'},
    )


@inventory.route("/inventory/bulk-assign", methods=["POST"])
@roles_required("ADMIN")
def bulk_assign():
    if not _csrf_ok():
        abort(400)
    try:
        item_id = int(request.form.get("item_type_id", ""))
        quantity = int(request.form.get("expected_qty", ""))
    except ValueError:
        abort(400)
    room_ids = request.form.getlist("room_ids")
    if item_id < 1 or quantity < 0 or quantity > 99999 or len(room_ids) > 250:
        flash("Choose an item, a valid quantity, and no more than 250 rooms.", "bad")
        return redirect(url_for("inventory.overview", _anchor="by-room"))
    try:
        selected_ids = sorted({int(value) for value in room_ids})
    except ValueError:
        abort(400)
    if not selected_ids:
        flash("Select at least one room to assign this item.", "bad")
        return redirect(url_for("inventory.overview", _anchor="by-room"))
    try:
        with transaction() as cursor:
            cursor.execute(
                "SELECT item_type_id FROM dbo.item_types WHERE item_type_id = ? AND is_active = 1",
                item_id,
            )
            if cursor.fetchone() is None:
                abort(404)
            assigned = 0
            for room_id in selected_ids:
                cursor.execute(
                    "SELECT location_id FROM dbo.locations WHERE location_id = ? AND is_active = 1",
                    room_id,
                )
                if cursor.fetchone() is None:
                    continue
                cursor.execute(
                    "UPDATE dbo.location_inventory SET expected_qty = ? WHERE location_id = ? AND item_type_id = ?",
                    quantity,
                    room_id,
                    item_id,
                )
                cursor.execute(
                    "INSERT INTO dbo.location_inventory (location_id, item_type_id, expected_qty) "
                    "SELECT ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM dbo.location_inventory WHERE location_id = ? AND item_type_id = ?)",
                    room_id,
                    item_id,
                    quantity,
                    room_id,
                    item_id,
                )
                assigned += 1
    except DB_INTEGRITY_ERROR_TYPES:
        flash("Inventory could not be assigned. Refresh and try again.", "bad")
        return redirect(url_for("inventory.overview", _anchor="by-room"))
    audit("inventory_bulk_assigned", "item_type", f"{item_id} assigned to {assigned} rooms")
    flash(f"Inventory updated for {assigned} rooms.", "ok")
    return redirect(url_for("inventory.overview", _anchor="by-room"))


@inventory.route("/inventory/copy-room", methods=["POST"])
@roles_required("ADMIN")
def copy_room_inventory():
    if not _csrf_ok():
        abort(400)
    try:
        source_id = int(request.form.get("source_room_id", ""))
        target_ids = sorted({int(value) for value in request.form.getlist("target_room_ids")})
    except ValueError:
        abort(400)
    if not target_ids or len(target_ids) > 250 or source_id in target_ids:
        flash("Choose a source room and one or more different destination rooms.", "bad")
        return redirect(url_for("inventory.overview", _anchor="by-room"))
    with transaction() as cursor:
        cursor.execute(
            "SELECT location_id FROM dbo.locations WHERE location_id = ? AND is_active = 1",
            source_id,
        )
        if cursor.fetchone() is None:
            abort(404)
        cursor.execute(
            "SELECT item_type_id, expected_qty FROM dbo.location_inventory WHERE location_id = ?",
            source_id,
        )
        source_inventory = cursor.fetchall()
        if not source_inventory:
            flash("The selected source room has no inventory to copy.", "bad")
            return redirect(url_for("inventory.overview", _anchor="by-room"))
        copied_to = 0
        for target_id in target_ids:
            cursor.execute(
                "SELECT location_id FROM dbo.locations WHERE location_id = ? AND is_active = 1",
                target_id,
            )
            if cursor.fetchone() is None:
                continue
            for item_id, quantity in source_inventory:
                cursor.execute(
                    "UPDATE dbo.location_inventory SET expected_qty = ? WHERE location_id = ? AND item_type_id = ?",
                    quantity,
                    target_id,
                    item_id,
                )
                cursor.execute(
                    "INSERT INTO dbo.location_inventory (location_id, item_type_id, expected_qty) "
                    "SELECT ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM dbo.location_inventory WHERE location_id = ? AND item_type_id = ?)",
                    target_id,
                    item_id,
                    quantity,
                    target_id,
                    item_id,
                )
            copied_to += 1
    audit("room_inventory_copied", "location", f"source {source_id} to {copied_to} rooms")
    flash(
        f"Inventory copied to {copied_to} rooms. Existing quantities for matching items were updated.",
        "ok",
    )
    return redirect(url_for("inventory.overview", _anchor="by-room"))


@inventory.route("/inventory/item-types", methods=["POST"])
@roles_required("ADMIN")
def add_item_type():
    if not _csrf_ok():
        abort(400)
    name = request.form.get("name", "").strip()
    description = request.form.get("description", "").strip()
    if not name or len(name) > 100:
        flash("Enter an item name of up to 100 characters.", "bad")
    elif len(description) > 500:
        flash("The item description must be 500 characters or fewer.", "bad")
    elif query_one("SELECT item_type_id FROM dbo.item_types WHERE LOWER(name) = LOWER(?)", (name,)):
        flash("An inventory item with that name already exists.", "bad")
    else:
        try:
            with transaction() as cursor:
                cursor.execute(
                    "INSERT INTO dbo.item_types (name, description) VALUES (?, ?)",
                    name,
                    description or None,
                )
        except DB_INTEGRITY_ERROR_TYPES:
            flash("An inventory item with that name already exists.", "bad")
        else:
            audit("item_type_added", "item_type", name)
            flash(f"Item '{name}' is available in the catalogue.", "ok")
    return redirect(url_for("inventory.overview", _anchor="catalogue"))


@inventory.route("/inventory/item-types/<int:item_id>", methods=["POST"])
@roles_required("ADMIN")
def edit_item_type(item_id: int):
    if not _csrf_ok():
        abort(400)
    name = request.form.get("name", "").strip()
    description = request.form.get("description", "").strip()
    if not name or len(name) > 100:
        flash("Enter an inventory item name of up to 100 characters.", "bad")
        return redirect(url_for("inventory.overview", _anchor="catalogue"))
    if len(description) > 500:
        flash("The item description must be 500 characters or fewer.", "bad")
        return redirect(url_for("inventory.overview", _anchor="catalogue"))
    if not query_all("SELECT item_type_id FROM dbo.item_types WHERE item_type_id = ?", (item_id,)):
        abort(404)
    duplicate = query_one(
        "SELECT item_type_id FROM dbo.item_types WHERE LOWER(name) = LOWER(?) AND item_type_id <> ?",
        (name, item_id),
    )
    if duplicate:
        flash("An inventory item with that name already exists.", "bad")
        return redirect(url_for("inventory.overview", _anchor="catalogue"))
    try:
        execute(
            "UPDATE dbo.item_types SET name = ?, description = ? WHERE item_type_id = ?",
            (name, description or None, item_id),
        )
    except DB_INTEGRITY_ERROR_TYPES:
        flash("An inventory item with that name already exists.", "bad")
        return redirect(url_for("inventory.overview", _anchor="catalogue"))
    audit("item_type_updated", "item_type", f"item type {item_id}")
    flash("Inventory item saved.", "ok")
    return redirect(url_for("inventory.overview", _anchor="catalogue"))


@inventory.route("/inventory/item-types/<int:item_id>/active", methods=["POST"])
@roles_required("ADMIN")
def set_item_type_active(item_id: int):
    if not _csrf_ok():
        abort(400)
    try:
        is_active = int(request.form.get("is_active", ""))
    except ValueError:
        abort(400)
    if is_active not in {0, 1}:
        abort(400)
    item = query_one(
        "SELECT name, is_active FROM dbo.item_types WHERE item_type_id = ?", (item_id,)
    )
    if item is None:
        abort(404)
    session["_inventory_status_undo"] = {"item_id": item_id, "is_active": item["is_active"]}
    execute("UPDATE dbo.item_types SET is_active = ? WHERE item_type_id = ?", (is_active, item_id))
    audit("item_type_status_changed", "item_type", f"{item_id}: active={is_active}")
    flash(
        "Inventory item activated."
        if is_active
        else "Inventory item deactivated; existing room assignments and check history are retained.",
        "ok",
    )
    return redirect(url_for("inventory.overview", _anchor="catalogue"))


@inventory.route("/inventory/item-types/<int:item_id>/undo-status", methods=["POST"])
@roles_required("ADMIN")
def undo_item_type_status(item_id: int):
    if not _csrf_ok():
        abort(400)
    undo = session.get("_inventory_status_undo")
    if not undo or undo.get("item_id") != item_id:
        abort(400)
    execute(
        "UPDATE dbo.item_types SET is_active = ? WHERE item_type_id = ?",
        (undo["is_active"], item_id),
    )
    session.pop("_inventory_status_undo", None)
    audit("item_type_status_undo", "item_type", str(item_id))
    flash("Inventory item status restored.", "ok")
    return redirect(url_for("inventory.overview", _anchor="catalogue"))


@inventory.route("/inventory/import.csv", methods=["POST"])
@roles_required("ADMIN")
def import_catalogue():
    if not _csrf_ok():
        abort(400)
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        flash("Choose a CSV file to import.", "bad")
        return redirect(url_for("inventory.overview", _anchor="catalogue"))
    try:
        text = upload.stream.read(1024 * 1024 + 1).decode("utf-8-sig")
        if len(text.encode("utf-8")) > 1024 * 1024:
            raise ValueError("The CSV file must be 1 MB or smaller.")
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames or not {"name", "description"}.issubset(
            {field.strip().lower() for field in reader.fieldnames}
        ):
            raise ValueError("The CSV must have name and description columns.")
        normalized_headers = {field.strip().lower(): field for field in reader.fieldnames}
        records = []
        for row in reader:
            name = (row.get(normalized_headers["name"]) or "").strip()
            description = (row.get(normalized_headers["description"]) or "").strip()
            if not name:
                continue
            if len(name) > 100 or len(description) > 500:
                raise ValueError(
                    "Names must be 100 characters or fewer and descriptions 500 or fewer."
                )
            records.append((name, description))
            if len(records) > 500:
                raise ValueError("Import no more than 500 inventory items at once.")
        if not records:
            raise ValueError("The CSV contains no inventory items.")
        seen = set()
        with transaction() as cursor:
            for name, description in records:
                key = name.casefold()
                if key in seen:
                    continue
                seen.add(key)
                cursor.execute(
                    "SELECT item_type_id FROM dbo.item_types WHERE LOWER(name) = LOWER(?)", name
                )
                existing = cursor.fetchone()
                if existing:
                    cursor.execute(
                        "UPDATE dbo.item_types SET description = ?, is_active = 1 WHERE item_type_id = ?",
                        description or None,
                        existing[0],
                    )
                else:
                    cursor.execute(
                        "INSERT INTO dbo.item_types (name, description) VALUES (?, ?)",
                        name,
                        description or None,
                    )
    except (UnicodeDecodeError, csv.Error, ValueError) as exc:
        flash(str(exc) or "The CSV could not be read.", "bad")
        return redirect(url_for("inventory.overview", _anchor="catalogue"))
    except DB_INTEGRITY_ERROR_TYPES:
        flash(
            "The inventory import conflicted with an existing catalogue item; no changes were saved.",
            "bad",
        )
        return redirect(url_for("inventory.overview", _anchor="catalogue"))
    audit("inventory_catalogue_imported", "item_type", f"{len(seen)} rows")
    flash(f"Imported or updated {len(seen)} inventory items.", "ok")
    return redirect(url_for("inventory.overview", _anchor="catalogue"))


@inventory.route("/room/<code>/inventory", methods=["GET", "POST"])
@roles_required("ADMIN")
def room_inventory(code: str):
    room = get_room(code)
    if request.method == "POST":
        if not _csrf_ok():
            abort(400)
        flash("Room inventory is managed from the room editor.", "ok")
    return redirect(url_for("admin.edit_room", code=room["code"]) + "#inventory")
