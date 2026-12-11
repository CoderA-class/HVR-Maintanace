import math
import os
import re
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path


from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import generate_password_hash

from app.db import DB_ERROR_TYPES, DB_INTEGRITY_ERROR_TYPES, query_all, query_one, transaction
from app.helpers import audit
from app.routes.auth import _csrf_ok, roles_required
from app.services.storage_service import (
    StorageServiceError,
    delete_object,
    download_object,
    object_info,
    storage_configured,
    upload_object,
)

admin = Blueprint("admin", __name__)

MAX_FLOORPLAN_BYTES = 2 * 1024 * 1024
MAX_FLOORPLAN_ROOMS = 250
SVG_NS = "http://www.w3.org/2000/svg"
SVG_TAGS = {"svg", "g", "path", "text"}
SVG_CLASSES = {"floorplan", "fp-title", "fp-area", "fp-alabel", "fp-room", "fp-num", "fp-sub"}
SVG_ATTRIBUTES = {
    "viewBox",
    "width",
    "height",
    "preserveAspectRatio",
    "class",
    "data-floor",
    "role",
    "aria-label",
    "x",
    "y",
    "text-anchor",
    "transform",
    "d",
    "tabindex",
    "data-room",
    "data-name",
    "fill",
    "stroke",
    "stroke-width",
}
ROOM_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,29}\Z")
LEVEL_CODE = re.compile(r"[a-z0-9][a-z0-9_-]{0,19}\Z")
USERNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,49}\Z")
NUMBER = re.compile(r"-?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?\Z")
PATH_DATA = re.compile(r"[MmZzLlHhVvCcSsQqTtAaEe0-9+.,\-\s]+\Z")
TRANSFORM = re.compile(
    r"(?:translate|rotate)\(\s*-?(?:\d+(?:\.\d*)?|\.\d+)"
    r"(?:[,\s]+-?(?:\d+(?:\.\d*)?|\.\d+)){0,2}\s*\)\Z"
)
MIN_PASSWORD_LENGTH = 10
CHECKLIST_IDENTIFIERS = {
    ("condition_items", "condition_item_id"),
    ("inspection_items", "inspection_item_id"),
}


def _assert_checklist_identifier(table: str, id_column: str) -> None:
    # These identifiers must come from the fixed checklist action branches, never request data.
    if (table, id_column) not in CHECKLIST_IDENTIFIERS:
        raise RuntimeError("Invalid checklist SQL identifier")


def _validate_floorplan(data: bytes) -> tuple[bytes, dict[str, str]]:
    if not data:
        raise ValueError("Choose an SVG floorplan to upload.")
    if len(data) > MAX_FLOORPLAN_BYTES:
        raise ValueError("The SVG must be 2 MB or smaller.")
    try:
        xml_source = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("The floorplan must be an SVG encoded as UTF-8.") from exc
    normalized_xml = xml_source.casefold()
    if "<!doctype" in normalized_xml or "<!entity" in normalized_xml:
        raise ValueError("The SVG cannot contain document types or custom entities.")
    try:
        root = ET.fromstring(xml_source)
    except ET.ParseError as exc:
        raise ValueError("The uploaded file is not valid SVG/XML.") from exc

    if root.tag != f"{{{SVG_NS}}}svg":
        raise ValueError("Upload an SVG document with an svg root element.")

    for metadata in list(root):
        if metadata.tag == f"{{{SVG_NS}}}metadata":
            root.remove(metadata)

    for element in root.iter():
        if not isinstance(element.tag, str):
            raise ValueError("The SVG contains an unsupported XML node.")
        if element.tag.startswith(f"{{{SVG_NS}}}"):
            tag = element.tag.removeprefix(f"{{{SVG_NS}}}")
        else:
            raise ValueError("The SVG contains an unsupported element or namespace.")
        if tag not in SVG_TAGS:
            raise ValueError(f"The SVG contains an unsupported element: {tag}.")

        for raw_name, value in element.attrib.items():
            if raw_name.startswith("{"):
                raise ValueError("The SVG contains an unsupported namespaced attribute.")
            if raw_name not in SVG_ATTRIBUTES:
                raise ValueError(f"The SVG contains an unsupported attribute: {raw_name}.")
            if raw_name == "class" and any(name not in SVG_CLASSES for name in value.split()):
                raise ValueError("The SVG contains an unsupported CSS class.")
            if raw_name == "d" and (len(value) > 100_000 or not PATH_DATA.fullmatch(value)):
                raise ValueError("The SVG contains invalid path data.")
            if raw_name == "transform" and not TRANSFORM.fullmatch(value):
                raise ValueError("The SVG contains an unsupported transform.")
            if raw_name in {"x", "y", "stroke-width"} and not NUMBER.fullmatch(value):
                raise ValueError(f"The SVG contains an invalid {raw_name} value.")
            if raw_name in {"width", "height"} and not re.fullmatch(
                r"(?:\d+(?:\.\d*)?|\.\d+)(?:px)?", value
            ):
                raise ValueError(f"The SVG contains an invalid {raw_name} value.")
            if raw_name in {"fill", "stroke"} and not re.fullmatch(
                r"(?:none|transparent|#[0-9A-Fa-f]{3,8}|[A-Za-z]+)", value
            ):
                raise ValueError(f"The SVG contains an invalid {raw_name} value.")
            if raw_name == "text-anchor" and value not in {"start", "middle", "end"}:
                raise ValueError("The SVG contains an invalid text-anchor value.")
            if raw_name == "role" and value not in {"img", "button"}:
                raise ValueError("The SVG contains an invalid role.")
            if raw_name == "tabindex" and value != "0":
                raise ValueError("The SVG contains an invalid tabindex.")

    view_box = root.attrib.get("viewBox", "")
    try:
        x, y, width, height = (float(part) for part in re.split(r"[\s,]+", view_box.strip()))
    except (ValueError, TypeError):
        raise ValueError("The SVG must have a valid four-number viewBox.") from None
    if (
        not all(math.isfinite(value) for value in (x, y, width, height))
        or width <= 0
        or height <= 0
    ):
        raise ValueError("The SVG viewBox must have a positive width and height.")

    room_names = {}
    for element in root.iter(f"{{{SVG_NS}}}g"):
        classes = set(element.attrib.get("class", "").split())
        code = element.attrib.get("data-room", "").strip()
        name = element.attrib.get("data-name", "").strip()
        if "fp-room" not in classes:
            if code or name:
                raise ValueError("Room identifiers must be on fp-room groups.")
            continue
        if not ROOM_CODE.fullmatch(code):
            raise ValueError("Each fp-room group must have a valid data-room code.")
        if len(name) > 100 or any(ord(char) < 32 for char in name):
            raise ValueError(f"Room {code} has an invalid data-name.")
        if not any(child.tag == f"{{{SVG_NS}}}path" for child in element):
            raise ValueError(f"Room {code} must contain a path shape.")
        room_names[code] = name

    codes = [
        element.attrib["data-room"].strip()
        for element in root.iter(f"{{{SVG_NS}}}g")
        if "fp-room" in element.attrib.get("class", "").split()
    ]
    if not codes:
        raise ValueError("The floorplan must contain at least one room with data-room.")
    if len(codes) > MAX_FLOORPLAN_ROOMS:
        raise ValueError(f"The floorplan can contain at most {MAX_FLOORPLAN_ROOMS} rooms.")
    if len({code.casefold() for code in codes}) != len(codes):
        raise ValueError("Each room code must appear only once in the floorplan.")

    ET.register_namespace("", SVG_NS)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True), room_names


def _admin_floorplans() -> tuple[list[dict], list[dict], list[dict]]:
    floors = query_all(
        """
        SELECT f.floor_id, f.level_code, f.level_name, f.svg_key,
               s.name AS section_name,
               COUNT(l.location_id) AS room_count
        FROM dbo.floors f
        JOIN dbo.sections s ON s.section_id = f.section_id
        LEFT JOIN dbo.locations l ON l.floor_id = f.floor_id AND l.is_active = 1
        GROUP BY f.floor_id, f.level_code, f.level_name, f.svg_key, s.name, s.sort_order, f.sort_order
        ORDER BY s.sort_order, f.sort_order
        """
    )
    sections = query_all(
        "SELECT section_id, code, name FROM dbo.sections ORDER BY sort_order, name"
    )
    rooms = query_all(
        """
        SELECT l.code, l.name, l.occupant_name, s.name AS section_name, f.level_name
        FROM dbo.locations l
        JOIN dbo.floors f ON f.floor_id = l.floor_id
        JOIN dbo.sections s ON s.section_id = f.section_id
        WHERE l.is_active = 1
        ORDER BY s.sort_order, f.sort_order, l.code
        """
    )
    return floors, sections, rooms


def _save_floorplan_database(
    section_id: int,
    level_code: str,
    level_name: str,
    svg_key: str,
    floor: dict | None,
    new_room_codes: list[str],
    room_names: dict[str, str],
) -> None:
    with transaction() as cursor:
        if floor is not None:
            floor_id = floor["floor_id"]
            cursor.execute(
                "UPDATE dbo.floors SET level_name = ? WHERE floor_id = ?",
                level_name,
                floor_id,
            )
        else:
            cursor.execute(
                "SELECT COALESCE(MAX(sort_order), 0) + 1 "
                "FROM dbo.floors WITH (UPDLOCK, HOLDLOCK) WHERE section_id = ?",
                section_id,
            )
            sort_order = cursor.fetchone()[0]
            if sort_order > 255:
                raise ValueError("This section cannot contain any more floors.")
            cursor.execute(
                """
                INSERT INTO dbo.floors
                    (section_id, level_code, level_name, svg_key, sort_order)
                OUTPUT INSERTED.floor_id
                VALUES (?, ?, ?, ?, ?)
                """,
                section_id,
                level_code,
                level_name,
                svg_key,
                sort_order,
            )
            floor_id = cursor.fetchone()[0]
        cursor.execute("SELECT location_type_id FROM dbo.location_types WHERE code = 'ROOM'")
        room_type = cursor.fetchone()
        if room_type is None:
            raise ValueError("The database has no ROOM location type.")
        for code in new_room_codes:
            cursor.execute(
                """
                INSERT INTO dbo.locations (floor_id, location_type_id, code, name)
                VALUES (?, ?, ?, ?)
                """,
                floor_id,
                room_type[0],
                code,
                room_names.get(code) or f"Room {code}",
            )


def _render_users(form_user: dict | None = None, form_error: str | None = None):
    users = query_all(
        """
        SELECT u.user_id, u.username, u.full_name, u.is_active, u.last_login_at,
               r.code AS role
        FROM dbo.users u
        JOIN dbo.roles r ON r.role_id = u.role_id
        ORDER BY u.username
        """
    )
    roles = query_all("SELECT code FROM dbo.roles ORDER BY code")
    return render_template(
        "admin_users.html",
        users=users,
        roles=roles,
        form_user=form_user,
        form_error=form_error,
    )


@admin.route("/admin/users", methods=["GET", "POST"])
@roles_required("ADMIN")
def users():
    if request.method == "GET":
        return _render_users()
    if not _csrf_ok():
        abort(400)

    username = request.form.get("username", "").strip()
    full_name = request.form.get("full_name", "").strip()
    role_code = request.form.get("role", "").strip().upper()
    is_active = 1 if request.form.get("is_active") == "1" else 0
    password = request.form.get("password", "")
    password_confirm = request.form.get("password_confirm", "")
    form_user = {
        "username": username,
        "full_name": full_name,
        "role": role_code,
        "is_active": is_active,
    }

    role = query_one("SELECT role_id FROM dbo.roles WHERE code = ?", (role_code,))
    error = None
    if not USERNAME.fullmatch(username):
        error = "Username must be 3–50 characters using letters, numbers, periods, underscores, or hyphens."
    elif not full_name or len(full_name) > 100:
        error = "Enter a full name of up to 100 characters."
    elif role is None:
        error = "Choose a valid account role."
    elif len(password) < MIN_PASSWORD_LENGTH:
        error = f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    elif len(password) > 1024:
        error = "Password must be 1024 characters or fewer."
    elif password != password_confirm:
        error = "The passwords do not match."
    elif query_one(
        "SELECT 1 AS found FROM dbo.users WHERE LOWER(username) = LOWER(?)",
        (username,),
    ):
        error = "That username is already in use."

    if error:
        return _render_users(form_user, error)

    password_hash = generate_password_hash(password)
    try:
        with transaction() as cursor:
            cursor.execute(
                """
                INSERT INTO dbo.users (username, password_hash, full_name, role_id, is_active)
                VALUES (?, ?, ?, ?, ?)
                """,
                username,
                password_hash,
                full_name,
                role["role_id"],
                is_active,
            )
    except DB_INTEGRITY_ERROR_TYPES:
        return _render_users(form_user, "That username is already in use.")

    audit("user_created", "user", f"Created {username} with role {role_code}")
    flash(f"User {username} was created.", "ok")
    return redirect(url_for("admin.users"))


@admin.route("/admin/users/<int:user_id>", methods=["GET", "POST"])
@roles_required("ADMIN")
def edit_user(user_id: int):
    user = query_one(
        """
        SELECT u.user_id, u.username, u.full_name, u.is_active,
               r.code AS role
        FROM dbo.users u
        JOIN dbo.roles r ON r.role_id = u.role_id
        WHERE u.user_id = ?
        """,
        (user_id,),
    )
    if user is None:
        abort(404)

    if request.method == "GET":
        return _render_users(user)
    if not _csrf_ok():
        abort(400)

    username = request.form.get("username", "").strip()
    full_name = request.form.get("full_name", "").strip()
    role_code = request.form.get("role", "").strip().upper()
    is_active = 1 if request.form.get("is_active") == "1" else 0
    password = request.form.get("password", "")
    password_confirm = request.form.get("password_confirm", "")
    form_user = {
        **user,
        "username": username,
        "full_name": full_name,
        "role": role_code,
        "is_active": is_active,
    }
    role = query_one("SELECT role_id FROM dbo.roles WHERE code = ?", (role_code,))
    error = None
    if not USERNAME.fullmatch(username):
        error = "Username must be 3–50 characters using letters, numbers, periods, underscores, or hyphens."
    elif not full_name or len(full_name) > 100:
        error = "Enter a full name of up to 100 characters."
    elif role is None:
        error = "Choose a valid account role."
    elif password and len(password) < MIN_PASSWORD_LENGTH:
        error = f"A new password must be at least {MIN_PASSWORD_LENGTH} characters."
    elif len(password) > 1024:
        error = "Password must be 1024 characters or fewer."
    elif password and password != password_confirm:
        error = "The passwords do not match."
    elif query_one(
        "SELECT 1 AS found FROM dbo.users WHERE LOWER(username) = LOWER(?) AND user_id <> ?",
        (username, user_id),
    ):
        error = "That username is already in use."
    elif user_id == session.get("user_id") and (role_code != "ADMIN" or not is_active):
        error = "You cannot remove your own administrator access."

    if error:
        return _render_users(form_user, error)

    password_hash = generate_password_hash(password) if password else None
    try:
        with transaction() as cursor:
            cursor.execute(
                """
                SELECT u.is_active, r.code AS role
                FROM dbo.users u WITH (UPDLOCK, HOLDLOCK)
                JOIN dbo.roles r ON r.role_id = u.role_id
                WHERE u.user_id = ?
                """,
                user_id,
            )
            current_user = cursor.fetchone()
            if current_user is None:
                abort(404)
            if (
                current_user[0]
                and current_user[1] == "ADMIN"
                and (not is_active or role_code != "ADMIN")
            ):
                cursor.execute(
                    """
                    SELECT COUNT(*)
                    FROM dbo.users u WITH (UPDLOCK, HOLDLOCK)
                    JOIN dbo.roles r ON r.role_id = u.role_id
                    WHERE u.is_active = 1 AND r.code = 'ADMIN'
                    """
                )
                if cursor.fetchone()[0] <= 1:
                    raise ValueError("At least one active administrator must remain.")

            invalidate_sessions = int(
                bool(password)
                or not current_user[0]
                or is_active != current_user[0]
                or role_code != current_user[1]
            )
            if password:
                cursor.execute(
                    """
                    UPDATE dbo.users
                    SET username = ?, full_name = ?, role_id = ?, is_active = ?,
                        password_hash = ?, updated_at = SYSUTCDATETIME(),
                        session_version = session_version + ?
                    WHERE user_id = ?
                    """,
                    username,
                    full_name,
                    role["role_id"],
                    is_active,
                    password_hash,
                    invalidate_sessions,
                    user_id,
                )
            else:
                cursor.execute(
                    """
                    UPDATE dbo.users
                    SET username = ?, full_name = ?, role_id = ?, is_active = ?,
                        updated_at = SYSUTCDATETIME(),
                        session_version = session_version + ?
                    WHERE user_id = ?
                    """,
                    username,
                    full_name,
                    role["role_id"],
                    is_active,
                    invalidate_sessions,
                    user_id,
                )
    except DB_INTEGRITY_ERROR_TYPES:
        return _render_users(form_user, "That username is already in use.")
    except ValueError as exc:
        return _render_users(form_user, str(exc))

    is_current_user = user_id == session.get("user_id")
    if is_current_user and invalidate_sessions:
        session.clear()
        flash("Your account security settings changed. Sign in again to continue.", "info")
        return redirect(url_for("auth.login"))
    if is_current_user:
        session.update(username=username, full_name=full_name, role=role_code)
    audit("user_updated", "user", f"Updated {username} (user ID {user_id})")
    flash(f"User {username} was updated.", "ok")
    return redirect(url_for("admin.edit_user", user_id=user_id))


@admin.route("/admin/rooms/<code>", methods=["GET", "POST"])
@roles_required("ADMIN")
def edit_room(code: str):
    room = query_one(
        """
        SELECT l.location_id, l.code, l.name, l.occupant_name,
               s.name AS section_name, f.level_name
        FROM dbo.locations l
        JOIN dbo.floors f ON f.floor_id = l.floor_id
        JOIN dbo.sections s ON s.section_id = f.section_id
        WHERE l.code = ? AND l.is_active = 1
        """,
        (code,),
    )
    if room is None:
        abort(404)
    inventory = query_all(
        """
        SELECT it.item_type_id AS id, it.name, it.description,
               li.expected_qty AS expected
        FROM dbo.location_inventory li
        JOIN dbo.item_types it ON it.item_type_id = li.item_type_id
        WHERE li.location_id = ?
        ORDER BY it.name
        """,
        (room["location_id"],),
    )
    available_inventory = query_all(
        """
        SELECT it.item_type_id AS id, it.name, it.description
        FROM dbo.item_types it
        WHERE NOT EXISTS (
            SELECT 1
            FROM dbo.location_inventory li
            WHERE li.location_id = ? AND li.item_type_id = it.item_type_id
        )
        ORDER BY it.name
        """,
        (room["location_id"],),
    )
    if request.method == "POST":
        if not _csrf_ok():
            abort(400)
        action = request.form.get("action", "save_room")
        if action in {"add_existing_inventory", "create_room_inventory"}:
            raw_qty = request.form.get("expected_qty", "").strip()
            if not raw_qty.isdigit() or len(raw_qty) > 5 or int(raw_qty) >= 100000:
                flash("Expected quantity must be a whole number from 0 to 99,999.", "bad")
                return redirect(url_for("admin.edit_room", code=code))
            expected_qty = int(raw_qty)
            try:
                with transaction() as cursor:
                    if action == "add_existing_inventory":
                        try:
                            item_type_id = int(request.form.get("item_type_id", ""))
                        except ValueError:
                            item_type_id = 0
                        cursor.execute(
                            """
                            SELECT it.item_type_id
                            FROM dbo.item_types it
                            WHERE it.item_type_id = ?
                              AND NOT EXISTS (
                                  SELECT 1 FROM dbo.location_inventory li
                                  WHERE li.location_id = ? AND li.item_type_id = it.item_type_id
                              )
                            """,
                            item_type_id,
                            room["location_id"],
                        )
                        item = cursor.fetchone()
                        if item is None:
                            flash(
                                "Choose an inventory item that is not already assigned to this room.",
                                "bad",
                            )
                            return redirect(url_for("admin.edit_room", code=code))
                        item_type_id = item[0]
                    elif action == "create_room_inventory":
                        item_name = request.form.get("item_name", "").strip()
                        description = request.form.get("item_description", "").strip()
                        if not item_name or len(item_name) > 100:
                            flash("Enter an inventory item name of up to 100 characters.", "bad")
                            return redirect(url_for("admin.edit_room", code=code))
                        if len(description) > 500:
                            flash("The item description must be 500 characters or fewer.", "bad")
                            return redirect(url_for("admin.edit_room", code=code))
                        cursor.execute(
                            """
                            SELECT item_type_id, description
                            FROM dbo.item_types WITH (UPDLOCK, HOLDLOCK)
                            WHERE name = ?
                            """,
                            item_name,
                        )
                        item = cursor.fetchone()
                        if item is None:
                            cursor.execute(
                                """
                                INSERT INTO dbo.item_types (name, description)
                                OUTPUT INSERTED.item_type_id
                                VALUES (?, ?)
                                """,
                                item_name,
                                description or None,
                            )
                            item_type_id = cursor.fetchone()[0]
                        else:
                            item_type_id = item[0]
                            if description and not item[1]:
                                cursor.execute(
                                    "UPDATE dbo.item_types SET description = ? WHERE item_type_id = ?",
                                    description,
                                    item_type_id,
                                )
                        cursor.execute(
                            "SELECT 1 FROM dbo.location_inventory WHERE location_id = ? AND item_type_id = ?",
                            room["location_id"],
                            item_type_id,
                        )
                        if cursor.fetchone():
                            flash(f"{item_name} is already assigned to this room.", "bad")
                            return redirect(url_for("admin.edit_room", code=code))
                    else:
                        abort(400)
                    cursor.execute(
                        """
                        INSERT INTO dbo.location_inventory (location_id, item_type_id, expected_qty)
                        VALUES (?, ?, ?)
                        """,
                        room["location_id"],
                        item_type_id,
                        expected_qty,
                    )
            except DB_INTEGRITY_ERROR_TYPES:
                flash(
                    "The item could not be added because it is already assigned to this room.",
                    "bad",
                )
                return redirect(url_for("admin.edit_room", code=code))
            audit(
                "room_inventory_item_added",
                "location",
                f"{code}: item type {item_type_id}, expected {expected_qty}",
            )
            flash(f"Inventory item added to room {code}.", "ok")
            return redirect(url_for("admin.edit_room", code=code))

        if action == "save_inventory":
            expected = {}
            inventory_error = None
            for item in inventory:
                item_id = item["id"]
                if request.form.get(f"remove_inventory_{item_id}") == "1":
                    expected[item_id] = None
                    continue
                raw = request.form.get(f"inventory_qty_{item_id}", "").strip()
                if not raw.isascii() or not raw.isdigit() or len(raw) > 5 or int(raw) >= 100000:
                    inventory_error = f"Enter a whole-number quantity from 0 to 99,999 for {item['name']}, or select Remove."
                    break
                expected[item_id] = int(raw)
            if inventory_error:
                flash(inventory_error, "bad")
                for item in inventory:
                    item["expected"] = request.form.get(f"inventory_qty_{item['id']}", "")
                    item["removing"] = request.form.get(f"remove_inventory_{item['id']}") == "1"
                return render_template(
                    "admin_room_edit.html",
                    room=room,
                    inventory=inventory,
                    available_inventory=available_inventory,
                )

            with transaction() as cursor:
                for item_type_id, qty in expected.items():
                    if qty is None:
                        cursor.execute(
                            "DELETE FROM dbo.location_inventory WHERE location_id = ? AND item_type_id = ?",
                            room["location_id"],
                            item_type_id,
                        )
                    else:
                        cursor.execute(
                            "UPDATE dbo.location_inventory SET expected_qty = ? WHERE location_id = ? AND item_type_id = ?",
                            qty,
                            room["location_id"],
                            item_type_id,
                        )
            audit("room_inventory_updated", "location", f"{code}: {len(expected)} inventory items")
            flash(f"Inventory saved for room {code}.", "ok")
            return redirect(url_for("admin.edit_room", code=code) + "#inventory")

        if action != "save_room":
            abort(400)

        name = request.form.get("name", "").strip()
        occupant_name = "\n".join(
            person.strip()
            for person in request.form.get("occupant_name", "").splitlines()
            if person.strip()
        )
        if not name or len(name) > 100:
            flash("Enter a room name of up to 100 characters.", "bad")
        elif len(occupant_name) > 500:
            flash("Assigned people must be 500 characters or fewer.", "bad")
        else:
            with transaction() as cursor:
                cursor.execute(
                    "UPDATE dbo.locations SET name = ?, occupant_name = ? WHERE location_id = ?",
                    name,
                    occupant_name or None,
                    room["location_id"],
                )
            audit("room_metadata_updated", "location", f"{code}: {name}")
            flash(f"Room details saved for {code}.", "ok")
            return redirect(url_for("admin.floorplans"))
        room["name"] = name
        room["occupant_name"] = occupant_name
    return render_template(
        "admin_room_edit.html",
        room=room,
        inventory=inventory,
        available_inventory=available_inventory,
    )


@admin.route("/admin/floorplans", methods=["GET", "POST"])
@roles_required("ADMIN")
def floorplans():
    if request.method == "POST":
        if not _csrf_ok():
            abort(400)

        try:
            section_id = int(request.form.get("section_id", ""))
        except ValueError:
            section_id = 0
        level_code = request.form.get("level_code", "").strip().lower()
        level_name = request.form.get("level_name", "").strip()
        upload = request.files.get("floorplan")

        try:
            if not section_id:
                raise ValueError("Choose a section.")
            if not LEVEL_CODE.fullmatch(level_code):
                raise ValueError(
                    "Floor code must use lowercase letters, numbers, hyphens, or underscores."
                )
            if not level_name or len(level_name) > 50:
                raise ValueError("Enter a floor name of up to 50 characters.")
            if (
                upload is None
                or not upload.filename
                or Path(upload.filename).suffix.lower() != ".svg"
            ):
                raise ValueError("Choose a floorplan file with the .svg extension.")
            if upload.mimetype not in {
                "image/svg+xml",
                "application/xml",
                "text/xml",
                "application/octet-stream",
            }:
                raise ValueError("Choose a valid SVG floorplan file.")

            svg_data, room_names = _validate_floorplan(upload.stream.read(MAX_FLOORPLAN_BYTES + 1))
            room_codes = list(room_names)
            section_rows = query_all(
                "SELECT section_id, code FROM dbo.sections WHERE section_id = ?",
                (section_id,),
            )
            if not section_rows:
                raise ValueError("The selected section does not exist.")
            section = section_rows[0]
            if not re.fullmatch(r"[a-z0-9_-]{1,20}", section["code"]):
                raise ValueError(
                    "The selected section has an invalid code; contact an administrator."
                )

            svg_key = f"{section['code']}_{level_code}"
            if len(svg_key) > 60:
                raise ValueError("The section and floor codes are too long for a floorplan key.")
            matching_floors = query_all(
                """
                SELECT floor_id, section_id, level_code, level_name, svg_key
                FROM dbo.floors
                WHERE svg_key = ? OR (section_id = ? AND level_code = ?)
                """,
                (svg_key, section_id, level_code),
            )
            floor = next(
                (
                    row
                    for row in matching_floors
                    if row["section_id"] == section_id and row["level_code"] == level_code
                ),
                None,
            )
            if any(
                row["svg_key"] == svg_key and row["section_id"] != section_id
                for row in matching_floors
            ):
                raise ValueError(
                    "The generated floorplan key is already assigned to another floor."
                )
            if floor is not None:
                svg_key = floor["svg_key"]

            placeholders = ",".join("?" for _ in room_codes)
            conflicts = query_all(
                f"""
                SELECT l.code, l.floor_id, f.svg_key
                FROM dbo.locations l
                JOIN dbo.floors f ON f.floor_id = l.floor_id
                WHERE l.code IN ({placeholders})
                """,
                tuple(room_codes),
            )
            floor_room_codes = set()
            if floor is not None:
                floor_room_codes = {
                    row["code"]
                    for row in query_all(
                        "SELECT code FROM dbo.locations WHERE floor_id = ?",
                        (floor["floor_id"],),
                    )
                }
            misplaced = []
            for row in conflicts:
                if floor is None or row["floor_id"] != floor["floor_id"]:
                    misplaced.append(row["code"])
                elif row["code"] not in room_codes:
                    raise ValueError(
                        f"Room code {row['code']} must match the existing code's capitalization."
                    )
            if misplaced:
                codes = ", ".join(misplaced)
                raise ValueError(
                    f"These room codes already belong to another floor: {codes}. Room codes must be unique."
                )
            new_room_codes = sorted(set(room_codes) - floor_room_codes)

            if storage_configured():
                bucket = current_app.config["SUPABASE_FLOORPLANS_BUCKET"]
                object_path = f"{svg_key}.svg"
                previous_exists = object_info(bucket, object_path) is not None
                if floor is None and previous_exists:
                    raise ValueError(
                        "A floorplan file with that key already exists. Contact an administrator."
                    )
                previous_data = download_object(bucket, object_path) if previous_exists else None
                upload_object(bucket, object_path, svg_data, "image/svg+xml", upsert=True)
                try:
                    _save_floorplan_database(
                        section_id,
                        level_code,
                        level_name,
                        svg_key,
                        floor,
                        new_room_codes,
                        room_names,
                    )
                except Exception:
                    try:
                        if previous_data is None:
                            delete_object(bucket, object_path)
                        else:
                            upload_object(
                                bucket,
                                object_path,
                                previous_data,
                                "image/svg+xml",
                                upsert=True,
                            )
                    except StorageServiceError:
                        current_app.logger.exception("Could not restore the prior floorplan object")
                    raise
            else:
                floorplan_dir = Path(current_app.instance_path) / "floorplans"
                floorplan_dir.mkdir(parents=True, exist_ok=True)
                destination = floorplan_dir / f"{svg_key}.svg"
                bundled_destination = (
                    Path(current_app.static_folder) / "floorplans" / f"{svg_key}.svg"
                )
                if floor is None and (destination.exists() or bundled_destination.exists()):
                    raise ValueError(
                        "A floorplan file with that key already exists. Contact an administrator."
                    )

                temp_path = None
                backup_path = None
                uploaded_installed = False
                preserve_backup = False
                try:
                    with tempfile.NamedTemporaryFile(
                        mode="wb",
                        prefix=".floorplan-",
                        suffix=".tmp",
                        dir=floorplan_dir,
                        delete=False,
                    ) as temp:
                        temp_path = Path(temp.name)
                        temp.write(svg_data)
                    if destination.exists():
                        with tempfile.NamedTemporaryFile(
                            prefix=".floorplan-backup-",
                            suffix=".tmp",
                            dir=floorplan_dir,
                            delete=False,
                        ) as backup:
                            backup_path = Path(backup.name)
                        backup_path.unlink()
                        os.replace(destination, backup_path)
                    os.rename(temp_path, destination)
                    temp_path = None
                    uploaded_installed = True
                    _save_floorplan_database(
                        section_id,
                        level_code,
                        level_name,
                        svg_key,
                        floor,
                        new_room_codes,
                        room_names,
                    )
                except Exception:
                    if backup_path is not None and backup_path.exists():
                        try:
                            os.replace(backup_path, destination)
                            backup_path = None
                        except OSError:
                            preserve_backup = True
                            current_app.logger.exception(
                                "Could not restore prior floorplan; backup preserved at %s",
                                backup_path,
                            )
                            raise
                    elif uploaded_installed:
                        destination.unlink(missing_ok=True)
                    raise
                finally:
                    if temp_path is not None:
                        temp_path.unlink(missing_ok=True)
                    if backup_path is not None and not preserve_backup:
                        backup_path.unlink(missing_ok=True)

            audit("floorplan_uploaded", "floor", f"{svg_key}: {len(new_room_codes)} rooms added")
            if floor is None:
                flash(f"Floorplan added with {len(new_room_codes)} rooms.", "ok")
            else:
                flash(
                    f"Floorplan updated. Added {len(new_room_codes)} new room(s); "
                    f"{len(floor_room_codes)} existing room(s) and their data were kept.",
                    "ok",
                )
            return redirect(url_for("admin.floorplans"))
        except ValueError as exc:
            flash(str(exc), "bad")
        except (OSError, UnicodeError):
            current_app.logger.exception("Floorplan upload could not be saved")
            flash("Could not save the floorplan. Check file permissions and try again.", "bad")
        except StorageServiceError:
            current_app.logger.exception("Floorplan upload could not be saved to private storage")
            flash("Could not save the floorplan to storage. Try again shortly.", "bad")
        except DB_ERROR_TYPES:
            current_app.logger.exception("Floorplan database update failed")
            flash("The floorplan could not be added because the database update failed.", "bad")

    floors, sections, rooms = _admin_floorplans()
    return render_template(
        "admin_floorplans.html",
        floors=floors,
        sections=sections,
        rooms=rooms,
    )


@admin.route("/admin/checklists", methods=["GET", "POST"])
@roles_required("ADMIN")
def checklists():
    if request.method == "POST":
        if not _csrf_ok():
            abort(400)

        action = request.form.get("action", "")
        if action == "undo_status":
            undo = session.get("_checklist_status_undo")
            if not isinstance(undo, dict) or undo.get("kind") not in {"condition", "inspection"}:
                abort(400)
            try:
                undo_item_id = int(undo.get("item_id", 0))
                undo_is_active = int(undo.get("is_active", -1))
            except (TypeError, ValueError):
                abort(400)
            if undo_item_id < 1 or undo_is_active not in {0, 1}:
                abort(400)
            table, id_column = (
                ("condition_items", "condition_item_id")
                if undo.get("kind") == "condition"
                else ("inspection_items", "inspection_item_id")
            )
            _assert_checklist_identifier(table, id_column)
            with transaction() as cursor:
                cursor.execute(
                    f"UPDATE dbo.{table} SET is_active = ? WHERE {id_column} = ?",
                    undo_is_active,
                    undo_item_id,
                )
            session.pop("_checklist_status_undo", None)
            audit("checklist_item_status_undo", "checklist", str(undo_item_id))
            flash("Checklist item status restored.", "ok")
            return redirect(url_for("admin.checklists"))

        if action in {"add_condition", "add_inspection"}:
            add_anchor = "condition-add" if action == "add_condition" else "inspection-add"
            name = request.form.get("name", "").strip()
            names = [
                value.strip()
                for value in request.form.get("names", "").splitlines()
                if value.strip()
            ] or [name]
            category = request.form.get("category", "").strip()
            limit = 100 if action == "add_condition" else 200
            if not names[0] or len(names) > 50 or any(len(value) > limit for value in names):
                flash(f"Enter up to 50 item names of {limit} characters or fewer.", "bad")
                return redirect(url_for("admin.checklists", _anchor=add_anchor))
            if action == "add_inspection" and (not category or len(category) > 100):
                flash("Enter an inspection category of up to 100 characters.", "bad")
                return redirect(url_for("admin.checklists", _anchor=add_anchor))

            if action == "add_condition":
                try:
                    with transaction() as cursor:
                        cursor.execute(
                            "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM dbo.condition_items"
                        )
                        sort_order = cursor.fetchone()[0]
                        added = 0
                        seen_names = set()
                        for item_name in names:
                            key = item_name.casefold()
                            if key in seen_names:
                                continue
                            seen_names.add(key)
                            duplicate = query_one(
                                "SELECT condition_item_id FROM dbo.condition_items WHERE LOWER(name) = LOWER(?)",
                                (item_name,),
                            )
                            if duplicate:
                                continue
                            cursor.execute(
                                "INSERT INTO dbo.condition_items (name, sort_order) VALUES (?, ?)",
                                item_name,
                                sort_order + added,
                            )
                            added += 1
                except DB_INTEGRITY_ERROR_TYPES:
                    flash("That condition check item already exists.", "bad")
                    return redirect(url_for("admin.checklists", _anchor=add_anchor))
                if not added:
                    flash("Those condition check items already exist.", "bad")
                    return redirect(url_for("admin.checklists", _anchor=add_anchor))
                audit("condition_item_added", "condition_item", f"{added} item(s)")
                flash(f"Added {added} condition check item(s).", "ok")
                return redirect(url_for("admin.checklists", _anchor=add_anchor))

            try:
                with transaction() as cursor:
                    canonical_category = query_one(
                        "SELECT category FROM dbo.inspection_items WHERE LOWER(category) = LOWER(?)",
                        (category,),
                    )
                    if canonical_category:
                        category = canonical_category["category"]
                    cursor.execute(
                        "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM dbo.inspection_items"
                    )
                    sort_order = cursor.fetchone()[0]
                    added = 0
                    seen_names = set()
                    for item_name in names:
                        key = item_name.casefold()
                        if key in seen_names:
                            continue
                        seen_names.add(key)
                        duplicate = query_one(
                            "SELECT inspection_item_id FROM dbo.inspection_items "
                            "WHERE LOWER(category) = LOWER(?) AND LOWER(name) = LOWER(?)",
                            (category, item_name),
                        )
                        if duplicate:
                            continue
                        cursor.execute(
                            "INSERT INTO dbo.inspection_items (category, name, sort_order) VALUES (?, ?, ?)",
                            category,
                            item_name,
                            sort_order + added,
                        )
                        added += 1
            except DB_INTEGRITY_ERROR_TYPES:
                flash("That inspection item already exists in this category.", "bad")
                return redirect(url_for("admin.checklists", _anchor=add_anchor))
            if not added:
                flash("Those inspection items already exist in this category.", "bad")
                return redirect(url_for("admin.checklists", _anchor=add_anchor))
            audit("inspection_item_added", "inspection_item", f"{category}: {added} item(s)")
            flash(f"Added {added} inspection item(s).", "ok")
            return redirect(url_for("admin.checklists", _anchor="inspection-add"))

        if action in {"set_condition_active", "set_inspection_active"}:
            try:
                item_id = int(request.form.get("item_id", ""))
                is_active = int(request.form.get("is_active", ""))
            except ValueError:
                abort(400)
            if item_id < 1 or is_active not in {0, 1}:
                abort(400)

            if action == "set_condition_active":
                table, id_column, entity = "condition_items", "condition_item_id", "condition_item"
                kind = "condition"
            else:
                table, id_column, entity = (
                    "inspection_items",
                    "inspection_item_id",
                    "inspection_item",
                )
                kind = "inspection"
            _assert_checklist_identifier(table, id_column)
            item = query_one(
                f"SELECT {id_column} AS id, is_active FROM dbo.{table} WHERE {id_column} = ?",
                (item_id,),
            )
            if item is None:
                abort(404)
            session["_checklist_status_undo"] = {
                "kind": kind,
                "item_id": item_id,
                "is_active": item["is_active"],
            }
            with transaction() as cursor:
                cursor.execute(
                    f"UPDATE dbo.{table} SET is_active = ? WHERE {id_column} = ?",
                    is_active,
                    item_id,
                )
            audit(f"{entity}_status_changed", entity, f"{item_id}: active={is_active}")
            flash("Checklist item status updated.", "ok")
            return redirect(url_for("admin.checklists"))

        if action in {"rename_condition", "rename_inspection"}:
            try:
                item_id = int(request.form.get("item_id", ""))
            except ValueError:
                abort(400)
            name = request.form.get("name", "").strip()
            is_condition = action == "rename_condition"
            table, id_column, entity, max_length = (
                ("condition_items", "condition_item_id", "condition_item", 100)
                if is_condition
                else ("inspection_items", "inspection_item_id", "inspection_item", 200)
            )
            _assert_checklist_identifier(table, id_column)
            category = request.form.get("category", "").strip()
            if (
                item_id < 1
                or not name
                or len(name) > max_length
                or (not is_condition and (not category or len(category) > 100))
            ):
                flash("Enter a valid checklist item name and category.", "bad")
                return redirect(url_for("admin.checklists"))
            if is_condition:
                duplicate = query_one(
                    "SELECT condition_item_id FROM dbo.condition_items WHERE LOWER(name) = LOWER(?) AND condition_item_id <> ?",
                    (name, item_id),
                )
            else:
                duplicate = query_one(
                    "SELECT inspection_item_id FROM dbo.inspection_items WHERE LOWER(category) = LOWER(?) AND LOWER(name) = LOWER(?) AND inspection_item_id <> ?",
                    (category, name, item_id),
                )
                canonical_category = query_one(
                    "SELECT category FROM dbo.inspection_items WHERE LOWER(category) = LOWER(?)",
                    (category,),
                )
                if canonical_category:
                    category = canonical_category["category"]
            if duplicate:
                flash("That checklist item already exists.", "bad")
                return redirect(url_for("admin.checklists"))
            with transaction() as cursor:
                if is_condition:
                    cursor.execute(
                        f"UPDATE dbo.{table} SET name = ? WHERE {id_column} = ?", name, item_id
                    )
                else:
                    cursor.execute(
                        f"UPDATE dbo.{table} SET name = ?, category = ? WHERE {id_column} = ?",
                        name,
                        category,
                        item_id,
                    )
            audit(f"{entity}_renamed", entity, str(item_id))
            flash("Checklist item updated. Existing reports retain their recorded answers.", "ok")
            return redirect(url_for("admin.checklists"))

        if action == "rename_category":
            old_category = request.form.get("old_category", "").strip()
            new_category = request.form.get("new_category", "").strip()
            if not old_category or not new_category or len(new_category) > 100:
                flash("Enter a category name of up to 100 characters.", "bad")
                return redirect(url_for("admin.checklists"))
            with transaction() as cursor:
                cursor.execute(
                    "UPDATE dbo.inspection_items SET category = ? WHERE LOWER(category) = LOWER(?)",
                    new_category,
                    old_category,
                )
            audit(
                "inspection_category_renamed",
                "inspection_category",
                f"{old_category} -> {new_category}",
            )
            flash("Inspection category renamed.", "ok")
            return redirect(url_for("admin.checklists"))

        if action in {"reorder_condition", "reorder_inspection"}:
            try:
                ordered_ids = [int(value) for value in request.form.getlist("item_ids")]
                moved_item_id = int(request.form.get("moved_item_id", "0"))
            except ValueError:
                abort(400)
            condition = action == "reorder_condition"
            table, id_column = (
                ("condition_items", "condition_item_id")
                if condition
                else ("inspection_items", "inspection_item_id")
            )
            _assert_checklist_identifier(table, id_column)
            category = request.form.get("category", "").strip()
            source_category = request.form.get("source_category", "").strip()
            if (
                not ordered_ids
                or len(ordered_ids) > 500
                or len(set(ordered_ids)) != len(ordered_ids)
            ):
                abort(400)
            if not condition and (not category or len(category) > 100):
                abort(400)
            with transaction() as cursor:
                if not condition and moved_item_id:
                    cursor.execute(
                        f"SELECT category FROM dbo.{table} WHERE {id_column} = ?", moved_item_id
                    )
                    current_item = cursor.fetchone()
                    if current_item is None or current_item[0] != source_category:
                        abort(400)
                    cursor.execute(
                        f"UPDATE dbo.{table} SET category = ?, sort_order = "
                        f"(SELECT COALESCE(MAX(sort_order), 0) + 1 FROM dbo.{table} WHERE LOWER(category) = LOWER(?)) "
                        f"WHERE {id_column} = ?",
                        category,
                        category,
                        moved_item_id,
                    )
                if condition:
                    cursor.execute(f"SELECT {id_column} FROM dbo.{table} ORDER BY sort_order, name")
                else:
                    cursor.execute(
                        f"SELECT {id_column} FROM dbo.{table} WHERE category = ? ORDER BY sort_order, name",
                        category,
                    )
                existing_ids = [row[0] for row in cursor.fetchall()]
                if set(existing_ids) != set(ordered_ids):
                    abort(400)
                for position, ordered_id in enumerate(ordered_ids, start=1):
                    cursor.execute(
                        f"UPDATE dbo.{table} SET sort_order = ? WHERE {id_column} = ?",
                        position * 10,
                        ordered_id,
                    )
            audit("checklist_items_reordered", "checklist", action.removeprefix("reorder_"))
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return "", 204
            flash("Checklist order saved.", "ok")
            return redirect(url_for("admin.checklists"))

        if action in {"move_condition", "move_inspection"}:
            try:
                item_id = int(request.form.get("item_id", ""))
            except ValueError:
                abort(400)
            direction = request.form.get("direction")
            if item_id < 1 or direction not in {"up", "down"}:
                abort(400)
            condition = action == "move_condition"
            table, id_column = (
                ("condition_items", "condition_item_id")
                if condition
                else ("inspection_items", "inspection_item_id")
            )
            _assert_checklist_identifier(table, id_column)
            category = request.form.get("category", "").strip()
            with transaction() as cursor:
                if condition:
                    cursor.execute(
                        f"SELECT {id_column}, sort_order FROM dbo.{table} ORDER BY sort_order, name"
                    )
                else:
                    cursor.execute(
                        f"SELECT {id_column}, sort_order FROM dbo.{table} WHERE category = ? ORDER BY sort_order, name",
                        category,
                    )
                ordered = cursor.fetchall()
                position = next(
                    (index for index, row in enumerate(ordered) if row[0] == item_id), None
                )
                target = (
                    position - 1
                    if position is not None and direction == "up"
                    else position + 1
                    if position is not None
                    else None
                )
                if position is not None and 0 <= target < len(ordered):
                    first, second = ordered[position], ordered[target]
                    cursor.execute(
                        f"UPDATE dbo.{table} SET sort_order = ? WHERE {id_column} = ?",
                        second[1],
                        first[0],
                    )
                    cursor.execute(
                        f"UPDATE dbo.{table} SET sort_order = ? WHERE {id_column} = ?",
                        first[1],
                        second[0],
                    )
            return redirect(url_for("admin.checklists"))

        abort(400)

    condition_items = query_all(
        "SELECT condition_item_id AS id, name, is_active, sort_order, "
        "(SELECT COUNT(DISTINCT r.check_id) FROM dbo.check_condition_results r WHERE r.condition_item_id = condition_items.condition_item_id) AS checks_used "
        "FROM dbo.condition_items "
        "ORDER BY is_active DESC, sort_order, name"
    )
    inspection_items = query_all(
        "SELECT inspection_item_id AS id, category, name, is_active, sort_order, "
        "(SELECT COUNT(DISTINCT r.check_id) FROM dbo.inspection_results r WHERE r.inspection_item_id = inspection_items.inspection_item_id) AS checks_used "
        "FROM dbo.inspection_items "
        "ORDER BY is_active DESC, sort_order, category, name"
    )
    condition_states = query_all(
        "SELECT state_id AS id, name FROM dbo.condition_states ORDER BY state_id"
    )
    return render_template(
        "admin_checklists_v2.html",
        condition_items=condition_items,
        inspection_items=inspection_items,
        condition_states=condition_states,
    )
