import io
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from flask import Flask
from PIL import Image
from werkzeug.datastructures import FileStorage

from app.services.check_image_service import (
    MAX_IMAGE_BYTES,
    CheckImageValidationError,
    PreparedCheckImage,
    delete_stored_check_images,
    local_image_path,
    prepare_check_images,
    register_uploaded_check_images,
    store_check_images,
)


def upload(data: bytes, filename: str = "photo.png") -> FileStorage:
    return FileStorage(stream=io.BytesIO(data), filename=filename)


class CheckImageServiceTests(unittest.TestCase):
    def test_prepare_image_normalizes_supported_image_to_jpeg(self):
        source = io.BytesIO()
        Image.new("RGB", (20, 10), color="teal").save(source, format="PNG")

        prepared = prepare_check_images([upload(source.getvalue())])

        self.assertEqual(len(prepared), 1)
        self.assertEqual(prepared[0].file_name, "photo.png")
        with Image.open(io.BytesIO(prepared[0].content)) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (20, 10))

    def test_prepare_image_accepts_upload_larger_than_previous_three_megabyte_limit(self):
        source = io.BytesIO()
        Image.new("RGB", (20, 10), color="teal").save(source, format="PNG")
        data = source.getvalue()
        data += b"\0" * (4 * 1024 * 1024 - len(data))

        prepared = prepare_check_images([upload(data)])

        self.assertEqual(len(prepared), 1)
        self.assertEqual(MAX_IMAGE_BYTES, 5 * 1024 * 1024)

    def test_prepare_image_accepts_other_common_image_formats(self):
        for image_format in ("BMP", "TIFF"):
            with self.subTest(image_format=image_format):
                source = io.BytesIO()
                Image.new("RGB", (20, 10), color="teal").save(source, format=image_format)

                prepared = prepare_check_images(
                    [upload(source.getvalue(), f"photo.{image_format.lower()}")]
                )

                with Image.open(io.BytesIO(prepared[0].content)) as image:
                    self.assertEqual(image.format, "JPEG")

    def test_image_preview_shows_only_preview_and_remove_control(self):
        project_root = Path(__file__).parents[1]
        script = (project_root / "public" / "static" / "JS" / "check_images.js").read_text(
            encoding="utf-8"
        )
        template = (project_root / "app" / "templates" / "check_form.html").read_text(
            encoding="utf-8"
        )

        self.assertNotIn("file.name", script)
        self.assertIn("remove.setAttribute('aria-label', 'Remove image')", script)
        self.assertIn("Each image can be up to 5 MB.", template)
        self.assertIn("const maxBytes = 5 * 1024 * 1024;", script)
        self.assertIn("files.some(file => file.size > maxBytes)", script)
        self.assertNotIn("allowedTypes", script)

    def test_camera_and_upload_are_independent_optional_image_choices(self):
        project_root = Path(__file__).parents[1]
        template = (project_root / "app" / "templates" / "check_form.html").read_text(
            encoding="utf-8"
        )
        image_section = template.split('class="card check-image-section"', 1)[1].split(
            "</section>", 1
        )[0]
        upload_input = image_section.split('name="check_images"', 1)[1].split(">", 1)[0]
        camera_input = image_section.split('name="check_images_camera"', 1)[1].split(">", 1)[0]

        self.assertIn('accept="image/*"', upload_input)
        self.assertIn('accept="image/*"', camera_input)
        self.assertIn("multiple", upload_input)
        self.assertNotIn("multiple", camera_input)
        self.assertNotIn("required", image_section)
        self.assertIn("either option", image_section)

    def test_photo_picker_does_not_require_browser_image_decoder_or_file_transfer_api(self):
        script = (Path(__file__).parents[1] / "public" / "static" / "JS" / "check_images.js").read_text(
            encoding="utf-8"
        )

        self.assertNotIn("createImageBitmap", script)
        self.assertNotIn("if (!canEditFiles) throw", script)

    def test_signed_upload_retry_uses_the_upsert_mode_returned_by_server(self):
        script = (Path(__file__).parents[1] / "public" / "static" / "JS" / "offline.js").read_text(
            encoding="utf-8"
        )

        self.assertIn("xhr.setRequestHeader('x-upsert', upsert ? 'true' : 'false')", script)
        self.assertIn("result.upsert,", script)

    def test_photos_are_optional_and_only_restored_for_queued_submissions(self):
        project_root = Path(__file__).parents[1]
        template = (project_root / "app" / "templates" / "check_form.html").read_text(
            encoding="utf-8"
        )
        offline_script = (project_root / "public" / "static" / "JS" / "offline.js").read_text(
            encoding="utf-8"
        )
        camera_input = template.split('name="check_images_camera"', 1)[1].split(">", 1)[0]

        self.assertIn("(optional)", template)
        image_section = template.split('class="card check-image-section"', 1)[1].split(
            "</section>", 1
        )[0]
        self.assertNotIn("required", image_section)
        self.assertIn('capture="environment"', camera_input)
        self.assertNotIn("multiple", camera_input)
        draft_fields = offline_script.split("const excludedDraftFields", 1)[1].split("]);", 1)[0]
        self.assertIn("'check_images', 'check_images_camera'", draft_fields)
        self.assertIn("fields: serializeForm(form)", offline_script)

    def test_empty_photo_selection_is_valid(self):
        self.assertEqual(prepare_check_images([]), [])

    def test_empty_file_input_placeholder_is_not_treated_as_a_photo(self):
        self.assertEqual(prepare_check_images([upload(b"", "upload")]), [])
        source = io.BytesIO()
        Image.new("RGB", (20, 10), color="teal").save(source, format="PNG")
        prepared = prepare_check_images([upload(b"", "upload"), upload(source.getvalue())])
        self.assertEqual(len(prepared), 1)

    def test_prepare_images_rejects_too_many_and_oversized_uploads(self):
        source = io.BytesIO()
        Image.new("RGB", (20, 10), color="teal").save(source, format="PNG")
        with self.assertRaises(CheckImageValidationError):
            prepare_check_images([upload(source.getvalue()) for _ in range(5)])
        with self.assertRaises(CheckImageValidationError):
            prepare_check_images([upload(b"x" * (MAX_IMAGE_BYTES + 1))])

    def test_prepare_image_rejects_unreadable_content(self):
        with self.assertRaises(CheckImageValidationError):
            prepare_check_images([upload(b"not an image")])

    def test_registered_storage_upload_is_verified_and_normalized(self):
        source = io.BytesIO()
        Image.new("RGB", (40, 20), color="teal").save(source, format="JPEG")
        image_bytes = source.getvalue()
        submission_id = str(uuid.uuid4())
        storage_path = f"{uuid.UUID(submission_id).hex}/{uuid.uuid4().hex}.jpg"
        app = Flask(__name__)
        app.config.update(
            SUPABASE_URL="https://project.supabase.co",
            SUPABASE_SERVICE_ROLE_KEY="test-service-role-key",
            SUPABASE_CHECK_IMAGES_BUCKET="check-images",
        )
        with (
            app.app_context(),
            patch(
                "app.services.check_image_service.object_info",
                return_value={"metadata": {"size": len(image_bytes), "mimetype": "image/jpeg"}},
            ),
            patch("app.services.check_image_service.download_object", return_value=image_bytes),
            patch("app.services.check_image_service.upload_object") as upload_object,
        ):
            registered = register_uploaded_check_images(submission_id, [storage_path])

        self.assertEqual(registered[0]["storage_provider"], "supabase")
        saved_image = upload_object.call_args.args[2]
        self.assertEqual(registered[0]["size_bytes"], len(saved_image))
        with Image.open(io.BytesIO(saved_image)) as saved:
            self.assertEqual(saved.format, "JPEG")
        upload_object.assert_called_once_with(
            "check-images", storage_path, saved_image, "image/jpeg", upsert=True
        )

    def test_registered_storage_upload_normalizes_camera_image_with_non_jpeg_metadata(self):
        source = io.BytesIO()
        Image.new("RGB", (40, 20), color="teal").save(source, format="PNG")
        image_bytes = source.getvalue()
        submission_id = str(uuid.uuid4())
        storage_path = f"{uuid.UUID(submission_id).hex}/{uuid.uuid4().hex}.jpg"
        app = Flask(__name__)
        app.config.update(
            SUPABASE_URL="https://project.supabase.co",
            SUPABASE_SERVICE_ROLE_KEY="test-service-role-key",
            SUPABASE_CHECK_IMAGES_BUCKET="check-images",
        )
        with (
            app.app_context(),
            patch(
                "app.services.check_image_service.object_info",
                return_value={"metadata": {"size": len(image_bytes), "mimetype": "image/png"}},
            ),
            patch("app.services.check_image_service.download_object", return_value=image_bytes),
            patch("app.services.check_image_service.upload_object") as upload_object,
        ):
            registered = register_uploaded_check_images(submission_id, [storage_path])

        self.assertEqual(registered[0]["content_type"], "image/jpeg")
        saved_image = upload_object.call_args.args[2]
        with Image.open(io.BytesIO(saved_image)) as saved:
            self.assertEqual(saved.format, "JPEG")

    def test_registered_storage_upload_rejects_objects_outside_submission_group(self):
        app = Flask(__name__)
        app.config.update(
            SUPABASE_URL="https://project.supabase.co",
            SUPABASE_SERVICE_ROLE_KEY="test-service-role-key",
            SUPABASE_CHECK_IMAGES_BUCKET="check-images",
        )
        with app.app_context(), self.assertRaises(CheckImageValidationError):
            register_uploaded_check_images(str(uuid.uuid4()), [f"{'0' * 32}/{'1' * 32}.jpg"])

    def test_local_image_storage_round_trips_and_deletes(self):
        with tempfile.TemporaryDirectory() as instance_path:
            app = Flask(__name__, instance_path=instance_path)
            image = PreparedCheckImage(file_name="photo.png", content=b"jpeg bytes")
            with (
                app.app_context(),
                patch.dict(
                    os.environ,
                    {
                        "SUPABASE_URL": "",
                        "SUPABASE_SERVICE_ROLE_KEY": "",
                        "SUPABASE_STORAGE_BUCKET": "check-images",
                    },
                ),
            ):
                stored = store_check_images(str(uuid.uuid4()), [image])
                path = local_image_path(stored[0]["storage_path"])
                self.assertEqual(stored[0]["storage_provider"], "local")
                self.assertEqual(path.read_bytes(), image.content)

                delete_stored_check_images(stored)
                self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
