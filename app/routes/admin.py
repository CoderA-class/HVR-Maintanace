import math
import os
import re
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import pyodbc
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for
from werkzeug.security import generate_password_hash

from app.db import query_all, query_one, transaction
from app.helpers import audit
from app.routes.auth import _csrf_ok, roles_required

admin = Blueprint("admin", __name__)

MAX_FLOORPLAN_BYTES = 2 * 1024 * 1024
MAX_FLOORPLAN_ROOMS = 250
SHARED_ROOM_FLOORS = {"KITCHEN": {"dogters_bottom", "seuns_bottom"}}
SVG_NS = "http://www.w3.org/2000/svg"
SVG_TAGS = {"svg", "g", "path", "text"}
SVG_CLASSES = {"floorplan", "fp-title", "fp-area", "fp-alabel", "fp-room", "fp-num", "fp-sub"}
SVG_ATTRIBUTES = {
    "viewBox", "width", "height", "preserveAspectRatio", "class", "data-floor",
    "role", "aria-label", "x", "y", "text-anchor", "transform", "d",
    "tabindex", "data-room", "data-name", "fill", "stroke", "stroke-width",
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
            if raw_name == "class" and any(
                name not in SVG_CLASSES for name in value.split()
            ):
                raise ValueError("The SVG contains an unsupported CSS class.")
            if raw_name == "d" and (
                len(value) > 100_000 or not PATH_DATA.fullmatch(value)
            ):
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
        x, y, width, height = (
            float(part) for part in re.split(r"[\s,]+", view_box.strip())
        )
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
               COUNT(l.location_id) + CASE
                   WHEN f.svg_key = 'seuns_bottom' AND EXISTS (
                       SELECT 1 FROM dbo.locations shared_room
                       WHERE shared_room.code = 'KITCHEN' AND shared_room.is_active = 1
                   ) THEN 1 ELSE 0
               END AS room_count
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
    is_active = request.form.get("is_active") == "1"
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
    elif not full_name or len(full_name) > 200:
        error = "Enter a full name of up to 200 characters."
    elif role is None:
        error = "Choose a valid account role."
    elif len(password) < MIN_PASSWORD_LENGTH:
        error = f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    elif len(password) > 1024:
        error = "Password must be 1024 characters or fewer."
    elif password != password_confirm:
        error = "The passwords do not match."
    elif query_one("SELECT 1 AS found FROM dbo.users WHERE username = ?", (username,)):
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
    except pyodbc.IntegrityError:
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
    is_active = request.form.get("is_active") == "1"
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
    elif not full_name or len(full_name) > 200:
        error = "Enter a full name of up to 200 characters."
    elif role is None:
        error = "Choose a valid account role."
    elif password and len(password) < MIN_PASSWORD_LENGTH:
        error = f"A new password must be at least {MIN_PASSWORD_LENGTH} characters."
    elif len(password) > 1024:
        error = "Password must be 1024 characters or fewer."
    elif password and password != password_confirm:
        error = "The passwords do not match."
    elif query_one(
        "SELECT 1 AS found FROM dbo.users WHERE username = ? AND user_id <> ?",
        (username, user_id),
    ):
        error = "That username is already in use."
    elif user_id == session.get("user_id") and (
        role_code != "ADMIN" or not is_active
    ):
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
            if current_user[0] and current_user[1] == "ADMIN" and (
                not is_active or role_code != "ADMIN"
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

            if password:
                cursor.execute(
                    """
                    UPDATE dbo.users
                    SET username = ?, full_name = ?, role_id = ?, is_active = ?,
                        password_hash = ?, updated_at = SYSUTCDATETIME()
                    WHERE user_id = ?
                    """,
                    username,
                    full_name,
                    role["role_id"],
                    is_active,
                    password_hash,
                    user_id,
                )
            else:
                cursor.execute(
                    """
                    UPDATE dbo.users
                    SET username = ?, full_name = ?, role_id = ?, is_active = ?,
                        updated_at = SYSUTCDATETIME()
                    WHERE user_id = ?
                    """,
                    username,
                    full_name,
                    role["role_id"],
                    is_active,
                    user_id,
                )
    except pyodbc.IntegrityError:
        return _render_users(form_user, "That username is already in use.")
    except ValueError as exc:
        return _render_users(form_user, str(exc))

    if user_id == session.get("user_id"):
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
                            flash("Choose an inventory item that is not already assigned to this room.", "bad")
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
            except pyodbc.IntegrityError:
                flash("The item could not be added because it is already assigned to this room.", "bad")
                return redirect(url_for("admin.edit_room", code=code))
            audit("room_inventory_item_added", "location", f"{code}: item type {item_type_id}, expected {expected_qty}")
            flash(f"Inventory item added to room {code}.", "ok")
            return redirect(url_for("admin.edit_room", code=code))

        name = request.form.get("name", "").strip()
        occupant_name = request.form.get("occupant_name", "").strip()
        expected = {}
        inventory_error = None
        for item in inventory:
            raw = request.form.get(f"exp_{item['id']}", "").strip()
            if not raw:
                expected[item["id"]] = None
            elif raw.isdigit() and len(raw) <= 5 and int(raw) < 100000:
                expected[item["id"]] = int(raw)
            else:
                inventory_error = f"Enter a valid expected quantity for {item['name']}."
                break
        if not name or len(name) > 100:
            flash("Enter a room name of up to 100 characters.", "bad")
        elif len(occupant_name) > 100:
            flash("The assigned occupant must be 100 characters or fewer.", "bad")
        elif inventory_error:
            flash(inventory_error, "bad")
        else:
            with transaction() as cursor:
                cursor.execute(
                    "UPDATE dbo.locations SET name = ?, occupant_name = ? WHERE location_id = ?",
                    name,
                    occupant_name or None,
                    room["location_id"],
                )
                for item_type_id, qty in expected.items():
                    if qty is None:
                        cursor.execute(
                            "DELETE FROM dbo.location_inventory WHERE location_id = ? AND item_type_id = ?",
                            room["location_id"],
                            item_type_id,
                        )
                    else:
                        cursor.execute(
                            """
                            MERGE dbo.location_inventory AS target
                            USING (SELECT ? AS location_id, ? AS item_type_id, ? AS qty) AS source
                            ON target.location_id = source.location_id
                               AND target.item_type_id = source.item_type_id
                            WHEN MATCHED THEN UPDATE SET expected_qty = source.qty
                            WHEN NOT MATCHED THEN
                                INSERT (location_id, item_type_id, expected_qty)
                                VALUES (source.location_id, source.item_type_id, source.qty);
                            """,
                            room["location_id"],
                            item_type_id,
                            qty,
                        )
            audit("room_metadata_updated", "location", f"{code}: {name}; inventory updated")
            flash(f"Room details and inventory saved for {code}.", "ok")
            return redirect(url_for("admin.floorplans"))
        room["name"] = name
        room["occupant_name"] = occupant_name
        for item in inventory:
            item["expected"] = request.form.get(f"exp_{item['id']}", "")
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
                raise ValueError("Floor code must use lowercase letters, numbers, hyphens, or underscores.")
            if not level_name or len(level_name) > 50:
                raise ValueError("Enter a floor name of up to 50 characters.")
            if upload is None or not upload.filename or Path(upload.filename).suffix.lower() != ".svg":
                raise ValueError("Choose a floorplan file with the .svg extension.")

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
                raise ValueError("The selected section has an invalid code; contact an administrator.")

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
                    row for row in matching_floors
                    if row["section_id"] == section_id and row["level_code"] == level_code
                ),
                None,
            )
            if any(
                row["svg_key"] == svg_key and row["section_id"] != section_id
                for row in matching_floors
            ):
                raise ValueError("The generated floorplan key is already assigned to another floor.")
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
                    shared_floors = SHARED_ROOM_FLOORS.get(row["code"])
                    if (
                        shared_floors
                        and svg_key in shared_floors
                        and row["svg_key"] in shared_floors
                        and room_names.get(row["code"]) == "Kitchen"
                    ):
                        continue
                    misplaced.append(row["code"])
                elif row["code"] not in room_codes:
                    raise ValueError(
                        f"Room code {row['code']} must match the existing code's capitalization."
                    )
            if misplaced:
                codes = ", ".join(misplaced)
                raise ValueError(f"These room codes already belong to another floor: {codes}. Room codes must be unique.")
            existing_shared_codes = {
                row["code"]
                for row in conflicts
                if row["code"] in SHARED_ROOM_FLOORS
                and svg_key in SHARED_ROOM_FLOORS[row["code"]]
                and row["svg_key"] in SHARED_ROOM_FLOORS[row["code"]]
                and room_names.get(row["code"]) == "Kitchen"
            }
            new_room_codes = sorted(
                set(room_codes) - floor_room_codes - existing_shared_codes
            )

            static_dir = Path(current_app.root_path) / "static" / "floorplans"
            static_dir.mkdir(parents=True, exist_ok=True)
            destination = static_dir / f"{svg_key}.svg"
            if floor is None and destination.exists():
                raise ValueError("A floorplan file with that key already exists. Contact an administrator.")

            temp_path = None
            backup_path = None
            uploaded_installed = False
            preserve_backup = False
            try:
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    prefix=".floorplan-",
                    suffix=".tmp",
                    dir=static_dir,
                    delete=False,
                ) as temp:
                    temp_path = Path(temp.name)
                    temp.write(svg_data)
                if destination.exists():
                    with tempfile.NamedTemporaryFile(
                        prefix=".floorplan-backup-",
                        suffix=".tmp",
                        dir=static_dir,
                        delete=False,
                    ) as backup:
                        backup_path = Path(backup.name)
                    backup_path.unlink()
                    os.replace(destination, backup_path)
                os.rename(temp_path, destination)
                temp_path = None
                uploaded_installed = True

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
                    cursor.execute(
                        "SELECT location_type_id FROM dbo.location_types WHERE code = 'ROOM'"
                    )
                    room_type = cursor.fetchone()
                    if room_type is None:
                        raise ValueError("The database has no ROOM location type.")
                    for code in new_room_codes:
                        cursor.execute(
                            """
                            INSERT INTO dbo.locations
                                (floor_id, location_type_id, code, name)
                            VALUES (?, ?, ?, ?)
                            """,
                            floor_id,
                            room_type[0],
                            code,
                            room_names.get(code) or f"Room {code}",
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
        except (OSError, UnicodeError) as exc:
            current_app.logger.exception("Floorplan upload could not be saved")
            flash(f"Could not save the floorplan: {exc}", "bad")
        except pyodbc.Error:
            current_app.logger.exception("Floorplan database update failed")
            flash("The floorplan could not be added because the database update failed.", "bad")

    floors, sections, rooms = _admin_floorplans()
    return render_template(
        "admin_floorplans.html",
        floors=floors,
        sections=sections,
        rooms=rooms,
    )
