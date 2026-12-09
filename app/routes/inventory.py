from flask import Blueprint, abort, flash, redirect, request, url_for

from app.db import execute, query_all
from app.helpers import audit, get_room
from app.routes.auth import _csrf_ok, roles_required

inventory = Blueprint("inventory", __name__)

@inventory.route("/inventory")
@roles_required("ADMIN")
def overview():
    return redirect(url_for("admin.floorplans"))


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
    else:
        execute(
            "INSERT INTO dbo.item_types (name, description) "
            "SELECT ?, ? WHERE NOT EXISTS (SELECT 1 FROM dbo.item_types WHERE name = ?)",
            (name, description or None, name),
        )
        audit("item_type_added", "item_type", name)
        flash(f"Item '{name}' is available. Set how many each room should have.", "ok")
    return redirect(url_for("admin.floorplans"))


@inventory.route("/inventory/item-types/<int:item_id>", methods=["POST"])
@roles_required("ADMIN")
def edit_item_type(item_id: int):
    if not _csrf_ok():
        abort(400)
    description = request.form.get("description", "").strip()
    if len(description) > 500:
        flash("The item description must be 500 characters or fewer.", "bad")
        return redirect(url_for("admin.floorplans"))
    if not query_all("SELECT item_type_id FROM dbo.item_types WHERE item_type_id = ?", (item_id,)):
        abort(404)
    execute(
        "UPDATE dbo.item_types SET description = ? WHERE item_type_id = ?",
        (description or None, item_id),
    )
    audit("item_type_description_updated", "item_type", f"item type {item_id}")
    flash("Inventory item description saved.", "ok")
    return redirect(url_for("admin.floorplans"))


@inventory.route("/room/<code>/inventory", methods=["GET", "POST"])
@roles_required("ADMIN")
def room_inventory(code: str):
    room = get_room(code)
    if request.method == "POST":
        if not _csrf_ok():
            abort(400)
        flash("Room inventory is managed from the room editor.", "ok")
    return redirect(url_for("admin.edit_room", code=room["code"]) + "#inventory")