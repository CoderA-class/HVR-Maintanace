import io
import re
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from flask import current_app
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

from app.services.storage_service import (
    StorageServiceError,
    create_signed_upload_url,
    delete_object,
    download_object,
    object_info,
    storage_configured,
    upload_object,
)

MAX_CHECK_IMAGES = 4
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000
MAX_IMAGE_EDGE = 1920
ALLOWED_IMAGE_FORMATS = {
    "AVIF",
    "BMP",
    "BLP",
    "CUR",
    "DDS",
    "GIF",
    "ICNS",
    "ICO",
    "JPEG",
    "JPEG2000",
    "MPO",
    "PCX",
    "PNG",
    "PPM",
    "PSD",
    "QOI",
    "SGI",
    "SUN",
    "TGA",
    "TIFF",
    "WEBP",
    "XBM",
    "XPM",
}
STORAGE_PATH = re.compile(r"([0-9a-f]{32})/([0-9a-f]{32})\.jpg\Z")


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
                    raise CheckImageValidationError("Choose a supported image format.")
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
                normalized_content = output.getvalue()
                if len(normalized_content) > MAX_IMAGE_BYTES:
                    raise CheckImageValidationError(
                        "A prepared photo is larger than 5 MB. Choose a smaller image."
                    )
        except CheckImageValidationError:
            raise
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            raise CheckImageValidationError(
                "One of the selected images could not be read. Choose a valid image file."
            ) from exc
        images.append(PreparedCheckImage(file_name=name, content=normalized_content))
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
        for index, image in enumerate(images, start=1):
            storage_path = f"{group}/{uuid.uuid4().hex}.jpg"
            if storage_configured():
                bucket = current_app.config["SUPABASE_CHECK_IMAGES_BUCKET"]
                upload_object(bucket, storage_path, image.content, "image/jpeg", upsert=False)
                stored.append(
                    {
                        "storage_provider": "supabase",
                        "storage_path": storage_path,
                        "file_name": f"Photo {index}.jpg",
                        "content_type": "image/jpeg",
                        "size_bytes": len(image.content),
                    }
                )
                continue
            target = _local_image_path(storage_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(image.content)
            stored.append(
                {
                    "storage_provider": "local",
                    "storage_path": storage_path,
                    "file_name": f"Photo {index}.jpg",
                    "content_type": "image/jpeg",
                    "size_bytes": len(image.content),
                }
            )
    except (OSError, CheckImageStorageError, StorageServiceError) as exc:
        try:
            delete_stored_check_images(stored)
        except CheckImageStorageError:
            current_app.logger.exception("Could not clean up partially stored check images")
        if isinstance(exc, CheckImageStorageError):
            raise
        raise CheckImageStorageError("Images could not be saved to storage.") from exc
    return stored


def create_check_image_upload(group_id: str, existing_path: str | None = None) -> dict:
    try:
        group = uuid.UUID(group_id).hex
    except ValueError as exc:
        raise CheckImageStorageError("The check image group identifier is invalid.") from exc
    if not storage_configured():
        raise CheckImageStorageError("Supabase Storage is not configured.")
    storage_path = existing_path or f"{group}/{uuid.uuid4().hex}.jpg"
    if not STORAGE_PATH.fullmatch(storage_path) or not storage_path.startswith(f"{group}/"):
        raise CheckImageStorageError("The check photo upload path is invalid.")
    try:
        upload_url = create_signed_upload_url(
            current_app.config["SUPABASE_CHECK_IMAGES_BUCKET"],
            storage_path,
            upsert=existing_path is not None,
        )
    except StorageServiceError as exc:
        raise CheckImageStorageError(
            "Supabase Storage could not prepare the photo upload."
        ) from exc
    return {"storage_path": storage_path, "upload_url": upload_url}


def register_uploaded_check_images(group_id: str, storage_paths: list[str]) -> list[dict]:
    try:
        group = uuid.UUID(group_id).hex
    except ValueError as exc:
        raise CheckImageStorageError("The check image group identifier is invalid.") from exc
    if len(storage_paths) > MAX_CHECK_IMAGES:
        raise CheckImageValidationError(
            f"Attach no more than {MAX_CHECK_IMAGES} images to one check."
        )

    registered = []
    bucket = current_app.config["SUPABASE_CHECK_IMAGES_BUCKET"]
    for index, path in enumerate(storage_paths, start=1):
        match = STORAGE_PATH.fullmatch(path or "")
        if not match or match.group(1) != group:
            raise CheckImageValidationError("One or more photo uploads do not match this check.")
        try:
            info = object_info(bucket, path)
        except StorageServiceError as exc:
            raise CheckImageStorageError(
                "Supabase Storage could not verify the uploaded photos."
            ) from exc
        if info is None:
            raise CheckImageValidationError("A photo upload is missing. Please choose it again.")
        metadata = info.get("metadata") or {}
        try:
            size_bytes = int(metadata.get("size") or info.get("size") or 0)
        except (TypeError, ValueError) as exc:
            raise CheckImageValidationError("A photo upload has invalid file details.") from exc
        content_type = (
            metadata.get("mimetype") or metadata.get("contentType") or info.get("contentType") or ""
        ).lower()
        if not 0 < size_bytes <= MAX_IMAGE_BYTES or content_type != "image/jpeg":
            raise CheckImageValidationError(
                "Each uploaded photo must be a JPEG of 5 MB or smaller. Please choose it again."
            )
        try:
            data = download_object(bucket, path)
        except StorageServiceError as exc:
            raise CheckImageStorageError(
                "Supabase Storage could not verify the uploaded photos."
            ) from exc
        if not data or len(data) != size_bytes:
            raise CheckImageValidationError("A photo upload is incomplete. Please choose it again.")
        prepared = prepare_check_images(
            [FileStorage(stream=io.BytesIO(data), filename=f"Photo {index}.jpg")]
        )[0]
        try:
            upload_object(bucket, path, prepared.content, "image/jpeg", upsert=True)
        except StorageServiceError as exc:
            raise CheckImageStorageError(
                "Supabase Storage could not finalize the uploaded photos."
            ) from exc
        registered.append(
            {
                "storage_provider": "supabase",
                "storage_path": path,
                "file_name": f"Photo {index}.jpg",
                "content_type": content_type,
                "size_bytes": len(prepared.content),
            }
        )
    return registered


def delete_stored_check_images(images: list[dict]) -> None:
    for image in images:
        if image["storage_provider"] == "supabase":
            try:
                delete_object(
                    current_app.config["SUPABASE_CHECK_IMAGES_BUCKET"], image["storage_path"]
                )
            except StorageServiceError as exc:
                raise CheckImageStorageError("The stored photo could not be removed.") from exc
            continue
        if image["storage_provider"] != "local":
            raise CheckImageStorageError("The stored image provider is invalid.")
        path = _local_image_path(image["storage_path"])
        if path.exists():
            path.unlink()


def local_image_path(storage_path: str) -> Path:
    return _local_image_path(storage_path)
