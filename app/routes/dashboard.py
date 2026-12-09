from flask import Blueprint, abort, current_app, jsonify, render_template, session

from app.db import DB_ERROR_TYPES
from app.routes.auth import login_required
from app.services.dashboard_service import (
    get_dashboard_data,
    get_room_detail,
    get_room_statuses,
)

dashboard = Blueprint("dashboard", __name__)


@dashboard.route("/dashboard")
@login_required
def index():
    return render_template(
        "dashboard.html",
        **get_dashboard_data(is_admin=session.get("role") == "ADMIN"),
    )


@dashboard.route("/api/room-status")
@login_required
def room_status():
    try:
        return jsonify(get_room_statuses())
    except DB_ERROR_TYPES:
        current_app.logger.exception("room-status query failed")
        return jsonify(error="database unavailable"), 503


@dashboard.route("/api/room/<room>")
@login_required
def room_detail(room: str):
    try:
        detail = get_room_detail(room)
    except DB_ERROR_TYPES:
        current_app.logger.exception("room detail query failed")
        return jsonify(error="database unavailable"), 503
    if detail is None:
        abort(404)
    return jsonify(detail)
