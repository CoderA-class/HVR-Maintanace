"""Copy local check photos and uploaded floorplans into private Supabase buckets."""

import argparse
import re
import sys
from pathlib import Path

from app import create_app
from app.db import query_all, transaction
from app.services.check_image_service import local_image_path
from app.services.storage_service import (
    StorageServiceError,
    object_info,
    storage_configured,
    upload_object,
)
from flask import current_app


FLOORPLAN_KEY = re.compile(r"[A-Za-z0-9_-]{1,60}\Z")


def copy_check_images(dry_run: bool = False) -> int:
    rows = query_all(
        "SELECT image_id, storage_path, content_type FROM dbo.check_images "
        "WHERE storage_provider = 'local' ORDER BY image_id"
    )
    bucket = current_app.config["SUPABASE_CHECK_IMAGES_BUCKET"]
    copied = 0
    for row in rows:
        source = local_image_path(row["storage_path"])
        already_uploaded = object_info(bucket, row["storage_path"]) is not None
        if not source.is_file() and not already_uploaded:
            raise FileNotFoundError("A local check photo referenced by the database is missing.")
        if not already_uploaded and not dry_run:
            upload_object(
                bucket,
                row["storage_path"],
                source.read_bytes(),
                row["content_type"] or "image/jpeg",
                upsert=True,
            )
            if object_info(bucket, row["storage_path"]) is None:
                raise StorageServiceError("Supabase Storage did not confirm the uploaded photo.")
        if dry_run:
            copied += 1
            continue
        with transaction() as cursor:
            cursor.execute(
                "UPDATE dbo.check_images SET storage_provider = 'supabase' "
                "WHERE image_id = ? AND storage_provider = 'local'",
                row["image_id"],
            )
        copied += 1
    return copied


def copy_floorplans(dry_run: bool = False) -> tuple[int, int]:
    rows = query_all("SELECT svg_key FROM dbo.floors ORDER BY floor_id")
    local_directories = (
        Path(current_app.instance_path) / "floorplans",
        Path(current_app.static_folder) / "floorplans",
    )
    copied = missing = 0
    bucket = current_app.config["SUPABASE_FLOORPLANS_BUCKET"]
    seen_keys = set()
    for row in rows:
        svg_key = row["svg_key"]
        if not isinstance(svg_key, str) or not FLOORPLAN_KEY.fullmatch(svg_key):
            raise ValueError("The database contains an invalid floorplan key.")
        object_path = f"{svg_key}.svg"
        seen_keys.add(svg_key)
        if object_info(bucket, object_path) is not None:
            continue
        source = next(
            (
                directory / object_path
                for directory in local_directories
                if (directory / object_path).is_file()
            ),
            None,
        )
        if source is None:
            missing += 1
            continue
        if not dry_run:
            upload_object(bucket, object_path, source.read_bytes(), "image/svg+xml", upsert=False)
        copied += 1

    for directory in local_directories:
        if not directory.is_dir():
            continue
        for source in directory.glob("*.svg"):
            svg_key = source.stem
            if svg_key in seen_keys or not FLOORPLAN_KEY.fullmatch(svg_key):
                continue
            seen_keys.add(svg_key)
            object_path = f"{svg_key}.svg"
            if object_info(bucket, object_path) is not None:
                continue
            if not dry_run:
                upload_object(
                    bucket, object_path, source.read_bytes(), "image/svg+xml", upsert=False
                )
            copied += 1
    return copied, missing


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Check the local files and bucket configuration without uploading or updating rows.",
    )
    args = parser.parse_args()
    app = create_app()
    with app.app_context():
        if not storage_configured():
            print(
                "Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY before migrating storage.",
                file=sys.stderr,
            )
            return 1
        try:
            photos = copy_check_images(dry_run=args.dry_run)
            floorplans, missing = copy_floorplans(dry_run=args.dry_run)
        except (OSError, ValueError, StorageServiceError) as exc:
            print(f"Storage migration stopped: {exc}", file=sys.stderr)
            return 1
    mode = "would copy" if args.dry_run else "copied"
    print(f"{photos} check photo(s) {mode}; {floorplans} floorplan(s) {mode}.")
    if missing:
        print(f"{missing} floorplan(s) were not found locally or in the bucket.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
