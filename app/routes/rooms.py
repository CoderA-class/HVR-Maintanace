import io
import ipaddress
import os
import re
import socket
import zipfile
from urllib.parse import urlsplit, urlunsplit

from PIL import Image, UnidentifiedImageError
from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from werkzeug.exceptions import NotFound

from app.db import query_all
from app.helpers import get_room
from app.routes.auth import _csrf_ok, login_required, roles_required

rooms = Blueprint("rooms", __name__)
MAX_QR_IMAGE_BYTES = 2 * 1024 * 1024
MAX_QR_IMAGE_PIXELS = 20_000_000
ROOM_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,29}\Z")


def _room_code_from_qr(value: str) -> str | None:
    value = value.strip()
    if ROOM_CODE.fullmatch(value):
        return value
    try:
        path = urlsplit(value).path
    except ValueError:
        return None
    match = re.fullmatch(r"/room/([^/]+)/?", path)
    if not match:
        return None
    code = match.group(1)
    return code if ROOM_CODE.fullmatch(code) else None


def _lan_ipv4() -> str | None:
    """Find the IPv4 address other devices on this network can use."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            address = sock.getsockname()[0]
            if not ipaddress.ip_address(address).is_link_local:
                return address
    except OSError:
        current_app.logger.info("Could not detect LAN address using the default route")

    try:
        addresses = socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        return None
    return next(
        (
            address
            for address in addresses
            if not ipaddress.ip_address(address).is_loopback
            and not ipaddress.ip_address(address).is_link_local
        ),
        None,
    )


def _is_local_host(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified


def room_url(code: str) -> str:
    """The address a QR code opens. Set APP_BASE_URL in .env so phones can reach it,
    e.g. APP_BASE_URL=http://192.168.1.50:5222"""
    configured_base = os.getenv("APP_BASE_URL", "").strip()
    base = configured_base or request.host_url
    parts = urlsplit(base)
    hostname = (parts.hostname or "").lower()
    if (
        parts.scheme.lower() not in {"http", "https"}
        or not hostname
        or parts.username
        or parts.password
    ):
        abort(503, description="Set APP_BASE_URL to a valid HTTP or HTTPS address for QR codes.")
    if not configured_base:
        configured_hosts = {
            value.strip().lower()
            for value in os.getenv("APP_ALLOWED_HOSTS", "").split(",")
            if value.strip()
        }
        try:
            is_loopback = ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            is_loopback = hostname == "localhost"
        if not is_loopback and parts.netloc.lower() not in configured_hosts:
            abort(
                400,
                description="This host is not approved for room QR links. Set APP_BASE_URL or APP_ALLOWED_HOSTS.",
            )
    if _is_local_host(parts.hostname or ""):
        address = _lan_ipv4()
        if not address:
            abort(
                503,
                description="Could not detect this computer's LAN address. Set APP_BASE_URL in .env.",
            )
        port = parts.port
        netloc = f"{address}:{port}" if port else address
        parts = parts._replace(netloc=netloc)
    base = urlunsplit(parts).rstrip("/")
    return f"{base}{url_for('rooms.room_link', code=code)}"


def _safe_name(code: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", code)


def _make_qr(code: str):
    try:
        import segno
    except ImportError:
        abort(503, description="QR support is not installed. Run: pip install segno")
    return segno.make(room_url(code), error="m", micro=False)


def _qr_bytes(code: str, kind: str) -> bytes:
    buf = io.BytesIO()
    qr = _make_qr(code)
    if kind == "svg":
        qr.save(buf, kind="svg", scale=10, border=4, dark="#000000", light="#ffffff")
    else:
        qr.save(buf, kind="png", scale=12, border=4, dark="#000000", light="#ffffff")
    return buf.getvalue()


def _qr_response(code: str, kind: str) -> Response:
    get_room(code)  # 404 for unknown rooms
    resp = Response(
        _qr_bytes(code, kind), mimetype="image/svg+xml" if kind == "svg" else "image/png"
    )
    resp.headers["Cache-Control"] = "private, max-age=300"
    if request.args.get("download"):
        resp.headers["Content-Disposition"] = (
            f'attachment; filename="room-{_safe_name(code)}-qr.{kind}"'
        )
    return resp


@rooms.route("/room/<code>")
@login_required
def room_link(code: str):
    """Target of room QR codes: authenticate, then choose a room task."""
    get_room(code)
    return redirect(url_for("rooms.room_start", code=code))


@rooms.route("/room/<code>/start")
@login_required
def room_start(code: str):
    room = get_room(code)
    return render_template("room_start.html", room=room)


@rooms.route("/room/lookup", methods=["POST"])
@login_required
def lookup_room():
    if not _csrf_ok():
        abort(400)
    code = request.form.get("room_code", "").strip()
    if not ROOM_CODE.fullmatch(code):
        flash("Enter a valid room number.", "bad")
        return redirect(url_for("dashboard.index"))
    try:
        get_room(code)
    except NotFound:
        flash("Room not found.", "bad")
        return redirect(url_for("dashboard.index"))
    return redirect(url_for("rooms.room_link", code=code))


@rooms.route("/room/scan", methods=["POST"])
@login_required
def scan_qr():
    if not _csrf_ok():
        abort(400)
    upload = request.files.get("qr_image")
    if upload is None or not upload.filename:
        flash("Choose or take a photo of a room QR code.", "bad")
        return redirect(url_for("dashboard.index"))

    image_data = upload.stream.read(MAX_QR_IMAGE_BYTES + 1)
    if len(image_data) > MAX_QR_IMAGE_BYTES:
        flash("QR code images must be 2 MB or smaller.", "bad")
        return redirect(url_for("dashboard.index"))

    try:
        with Image.open(io.BytesIO(image_data)) as source:
            if source.format not in {"PNG", "JPEG", "WEBP"}:
                raise ValueError("Choose a PNG, JPEG, or WebP image.")
            if source.width * source.height > MAX_QR_IMAGE_PIXELS:
                raise ValueError("The QR image dimensions are too large.")
            source.load()
            image = source.convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        flash(str(exc) or "The uploaded file is not a readable image.", "bad")
        return redirect(url_for("dashboard.index"))

    import cv2
    import numpy as np

    image_array = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)
    decoded, _, _ = cv2.QRCodeDetector().detectAndDecode(image_array)
    code = _room_code_from_qr(decoded) if decoded else None
    if code is None:
        flash("No valid room QR code was found in that image.", "bad")
        return redirect(url_for("dashboard.index"))

    try:
        get_room(code)
    except NotFound:
        flash("That QR code does not match an active room.", "bad")
        return redirect(url_for("dashboard.index"))
    return redirect(url_for("rooms.room_link", code=code))


@rooms.route("/room/<code>/qr.svg")
@login_required
def qr_svg(code: str):
    return _qr_response(code, "svg")


@rooms.route("/room/<code>/qr.png")
@login_required
def qr_png(code: str):
    return _qr_response(code, "png")


@rooms.route("/room/<code>/qr-label")
@login_required
def qr_label(code: str):
    room = get_room(code)
    return render_template("qr_label.html", room=room, url=room_url(code))


def _all_rooms() -> list[dict]:
    return query_all(
        """
        SELECT l.code, s.name AS section_name, f.level_name
        FROM dbo.locations l
        JOIN dbo.floors f   ON f.floor_id = l.floor_id
        JOIN dbo.sections s ON s.section_id = f.section_id
        ORDER BY s.sort_order, f.sort_order, l.code
        """
    )


@rooms.route("/qr-codes")
@roles_required("ADMIN")
def qr_sheet():
    return render_template("qr_sheet.html", rooms=_all_rooms())


@rooms.route("/qr-codes.zip")
@roles_required("ADMIN")
def qr_zip():
    """All room QR codes as PNG files in one download."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for r in _all_rooms():
            z.writestr(f"room-{_safe_name(r['code'])}-qr.png", _qr_bytes(r["code"], "png"))
    resp = Response(buf.getvalue(), mimetype="application/zip")
    resp.headers["Content-Disposition"] = 'attachment; filename="hvr-room-qr-codes.zip"'
    return resp
