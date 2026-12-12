import hashlib
import re
from pathlib import Path
from functools import lru_cache
from time import monotonic

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    jsonify,
    render_template,
    send_from_directory,
    session,
    url_for,
)

from app.db import DB_ERROR_TYPES
from app.routes.auth import login_required
from app.services.dashboard_service import (
    get_dashboard_data,
    get_room_detail,
    get_room_statuses,
)
from app.services.storage_service import (
    StorageServiceError,
    download_object,
    object_info,
    storage_configured,
)

dashboard = Blueprint("dashboard", __name__)
FLOORPLAN_KEY = re.compile(r"[A-Za-z0-9_-]{1,60}\Z")


@lru_cache(maxsize=256)
def _cached_floorplan_info(bucket: str, object_path: str, cache_slot: int):
    return object_info(bucket, object_path)


def _floorplan_path(svg_key: str) -> Path | None:
    if not FLOORPLAN_KEY.fullmatch(svg_key):
        return None
    filename = f"{svg_key}.svg"
    for directory in (
        Path(current_app.instance_path) / "floorplans",
        Path(current_app.static_folder) / "floorplans",
    ):
        candidate = directory / filename
        if candidate.is_file():
            return candidate
    return None


@dashboard.route("/dashboard")
@login_required
def index():
    dashboard_data = get_dashboard_data(is_admin=session.get("role") == "ADMIN")
    floorplan_urls = {}
    for floor in dashboard_data["floors"]:
        svg_key = floor["svg_key"]
        path = _floorplan_path(svg_key)
        if storage_configured():
            try:
                info = _cached_floorplan_info(
                    current_app.config["SUPABASE_FLOORPLANS_BUCKET"],
                    f"{svg_key}.svg",
                    int(monotonic() // 300),
                )
            except StorageServiceError:
                current_app.logger.exception("Could not check the floorplan version in Storage")
                info = None
            if info is not None:
                updated_at = info.get("updated_at") or info.get("created_at") or svg_key
                version = hashlib.sha256(str(updated_at).encode("utf-8")).hexdigest()[:16]
                floorplan_urls[svg_key] = url_for("dashboard.floorplan", svg_key=svg_key, v=version)
            elif path is not None:
                version = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
                floorplan_urls[svg_key] = url_for("dashboard.floorplan", svg_key=svg_key, v=version)
        elif path is not None:
            version = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
            floorplan_urls[svg_key] = url_for("dashboard.floorplan", svg_key=svg_key, v=version)
    return render_template(
        "dashboard.html",
        floorplan_urls=floorplan_urls,
        **dashboard_data,
    )


@dashboard.route("/floorplans/<svg_key>.svg")
@login_required
def floorplan(svg_key: str):
    if not FLOORPLAN_KEY.fullmatch(svg_key):
        abort(404)
    path = _floorplan_path(svg_key)
    data = None
    if storage_configured():
        try:
            data = download_object(
                current_app.config["SUPABASE_FLOORPLANS_BUCKET"],
                f"{svg_key}.svg",
                allow_not_found=True,
            )
        except StorageServiceError:
            current_app.logger.exception("Could not load a floorplan from Supabase Storage")
            abort(503, description="The floorplan is temporarily unavailable. Try again shortly.")
    if data is not None:
        response = Response(data, mimetype="image/svg+xml")
    elif path is not None:
        response = send_from_directory(path.parent, path.name, mimetype="image/svg+xml")
    else:
        abort(404)
    response.headers["Cache-Control"] = "private, max-age=0, must-revalidate"
    return response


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
    if session.get("role") != "ADMIN":
        detail.pop("occupant", None)
        detail.pop("tickets", None)
    return jsonify(detail)
