import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

from flask import Flask

from scripts.migrate_storage_objects import copy_check_images, copy_floorplans


class StorageMigrationTests(unittest.TestCase):
    def test_check_image_provider_changes_only_after_remote_object_exists(self):
        with tempfile.TemporaryDirectory() as directory:
            photo = Path(directory) / "photo.jpg"
            photo.write_bytes(b"jpeg data")
            cursor = Mock()
            events = []

            @contextmanager
            def transaction():
                yield cursor

            def upload(*_args, **_kwargs):
                events.append("upload")

            def info(*_args, **_kwargs):
                return None if events == [] else {"name": "photo.jpg"}

            app = Flask(__name__)
            app.config["SUPABASE_CHECK_IMAGES_BUCKET"] = "check-images"
            with (
                app.app_context(),
                patch(
                    "scripts.migrate_storage_objects.query_all",
                    return_value=[
                        {
                            "image_id": 9,
                            "storage_path": "a" * 32 + "/" + "b" * 32 + ".jpg",
                            "content_type": "image/jpeg",
                        }
                    ],
                ),
                patch("scripts.migrate_storage_objects.local_image_path", return_value=photo),
                patch("scripts.migrate_storage_objects.object_info", side_effect=info),
                patch("scripts.migrate_storage_objects.upload_object", side_effect=upload),
                patch("scripts.migrate_storage_objects.transaction", side_effect=transaction),
            ):
                self.assertEqual(copy_check_images(), 1)

            self.assertEqual(events, ["upload"])
            cursor.execute.assert_called_once()
            self.assertIn("storage_provider = 'supabase'", cursor.execute.call_args.args[0])

    def test_floorplan_migration_discovers_local_svg_even_without_database_row(self):
        with tempfile.TemporaryDirectory() as directory:
            static_dir = Path(directory) / "static"
            floorplan_dir = static_dir / "floorplans"
            floorplan_dir.mkdir(parents=True)
            (floorplan_dir / "new-wing.svg").write_text("<svg/>", encoding="utf-8")
            app = Flask(__name__, static_folder=str(static_dir))
            app.config["SUPABASE_FLOORPLANS_BUCKET"] = "floorplans"
            with (
                app.app_context(),
                patch("scripts.migrate_storage_objects.query_all", return_value=[]),
                patch("scripts.migrate_storage_objects.object_info", return_value=None),
                patch("scripts.migrate_storage_objects.upload_object") as upload,
            ):
                self.assertEqual(copy_floorplans(), (1, 0))

            upload.assert_called_once_with(
                "floorplans", "new-wing.svg", b"<svg/>", "image/svg+xml", upsert=False
            )


if __name__ == "__main__":
    unittest.main()
