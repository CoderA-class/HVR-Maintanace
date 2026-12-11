import io
import re
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from flask import current_app
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

MAX_CHECK_IMAGES = 4
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000
MAX_IMAGE_EDGE = 1920
ALLOWED_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}
STORAGE_PATH = re.compile(r"[0-9a-f]{32}/[0-9a-f]{32}\.jpg\Z")


class CheckImageValidationError(ValueError):
    pass


class CheckImageStorageError(RuntimeError):
    pass


@dataclass(frozen=True)
class PreparedCheckImage:
    file_name: str
    content: bytes


def prepare_check_images(files: list[FileStorage]) -> list[PreparedCheckImage]:
    selected = [upload for upload in files if upload and upload.filename]
    if len(selected) > MAX_CHECK_IMAGES:
        raise CheckImageValidationError(
            f"Attach no more than {MAX_CHECK_IMAGES} images to one check."
        )

    images = []
    for upload in selected:
        name = secure_filename(Path(upload.filename).name)[:255] or "photo"
        data = upload.stream.read(MAX_IMAGE_BYTES + 1)
        if len(data) > MAX_IMAGE_BYTES:
            raise CheckImageValidationError("Each image must be 5 MB or smaller.")
        try:
            with Image.open(io.BytesIO(data)) as source:
                if source.format not in ALLOWED_IMAGE_FORMATS:
                    raise CheckImageValidationError("Choose JPEG, PNG, or WebP images.")
                if source.width * source.height > MAX_IMAGE_PIXELS:
                    raise CheckImageValidationError(
                        "The selected image has dimensions that are too large."
                    )
                source.load()
                image = ImageOps.exif_transpose(source)
                if "A" in image.getbands():
                    foreground = image.convert("RGBA")
                    normalized = Image.new("RGB", foreground.size, "white")
                    normalized.paste(foreground, mask=foreground.getchannel("A"))
                else:
                    normalized = image.convert("RGB")
                normalized.thumbnail(
                    (MAX_IMAGE_EDGE, MAX_IMAGE_EDGE),
                    Image.Resampling.LANCZOS,
                )
                output = io.BytesIO()
                normalized.save(output, format="JPEG", quality=82, optimize=True)
        except CheckImageValidationError:
            raise
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            raise CheckImageValidationError(
                "One of the selected images could not be read. Choose a valid JPEG, PNG, or WebP image."
            ) from exc
        images.append(PreparedCheckImage(file_name=name, content=output.getvalue()))
    return images


def _local_image_path(storage_path: str) -> Path:
    if not STORAGE_PATH.fullmatch(storage_path):
        raise CheckImageStorageError("The stored image path is invalid.")
    path = PurePosixPath(storage_path)
    root = (Path(current_app.instance_path) / "check-images").resolve()
    target = (root / Path(*path.parts)).resolve()
    if root not in target.parents:
        raise CheckImageStorageError("The stored image path is invalid.")
    return target


def store_check_images(
    group_id: str,
    images: list[PreparedCheckImage],
) -> list[dict]:
    if not images:
        return []
    try:
        group = uuid.UUID(group_id).hex
    except ValueError as exc:
        raise CheckImageStorageError("The check image group identifier is invalid.") from exc

    stored = []
    try:
        for image in images:
            storage_path = f"{group}/{uuid.uuid4().hex}.jpg"
            target = _local_image_path(storage_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(image.content)
            stored.append(
                {
                    "storage_provider": "local",
                    "storage_path": storage_path,
                    "file_name": image.file_name,
                    "content_type": "image/jpeg",
                    "size_bytes": len(image.content),
                }
            )
    except (OSError, CheckImageStorageError) as exc:
        try:
            delete_stored_check_images(stored)
        except CheckImageStorageError:
            current_app.logger.exception("Could not clean up partially stored check images")
        if isinstance(exc, CheckImageStorageError):
            raise
        raise CheckImageStorageError("Images could not be saved to local storage.") from exc
    return stored


def delete_stored_check_images(images: list[dict]) -> None:
    for image in images:
        if image["storage_provider"] != "local":
            raise CheckImageStorageError("The stored image provider is invalid.")
        path = _local_image_path(image["storage_path"])
        if path.exists():
            path.unlink()


def local_image_path(storage_path: str) -> Path:
    return _local_image_path(storage_path)
