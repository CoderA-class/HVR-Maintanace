import json
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from flask import Flask

from app.services.storage_service import (
    StorageServiceError,
    create_signed_read_url,
    create_signed_upload_url,
    upload_object,
)


class StorageServiceTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config.update(
            SUPABASE_URL="https://project.supabase.co",
            SUPABASE_SERVICE_ROLE_KEY="test-service-role-key",
            SUPABASE_STORAGE_TIMEOUT=5,
        )

    @staticmethod
    def response(payload=b"{}"):
        class FakeResponse:
            headers = {"Content-Type": "application/json"}

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return payload

        return FakeResponse()

    def test_signed_read_url_is_limited_to_configured_project_host(self):
        payload = json.dumps(
            {"signedURL": "/object/sign/check-images/group/photo.jpg?token=temporary"}
        ).encode()
        with (
            self.app.app_context(),
            patch("app.services.storage_service.urlopen", return_value=self.response(payload)),
        ):
            url = create_signed_read_url("check-images", "group/photo.jpg")

        parsed = urlsplit(url)
        self.assertEqual(parsed.scheme, "https")
        self.assertEqual(parsed.netloc, "project.supabase.co")
        self.assertIn("token=temporary", parsed.query)

    def test_signed_upload_url_attaches_separate_token_when_needed(self):
        payload = json.dumps(
            {"url": "/object/upload/sign/check-images/group/photo.jpg", "token": "temporary"}
        ).encode()
        with (
            self.app.app_context(),
            patch(
                "app.services.storage_service.urlopen", return_value=self.response(payload)
            ) as urlopen,
        ):
            url = create_signed_upload_url("check-images", "group/photo.jpg")

        self.assertIn("/storage/v1/object/upload/sign/check-images/group/photo.jpg", url)
        self.assertIn("token=temporary", url)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.method, "POST")
        self.assertIn(b'"upsert": false', request.data)

    def test_signed_url_from_unexpected_host_is_rejected(self):
        payload = json.dumps({"signedURL": "https://attacker.invalid/object/read"}).encode()
        with (
            self.app.app_context(),
            patch("app.services.storage_service.urlopen", return_value=self.response(payload)),
            self.assertRaises(StorageServiceError),
        ):
            create_signed_read_url("check-images", "group/photo.jpg")

    def test_object_upload_sends_service_key_only_in_headers(self):
        with (
            self.app.app_context(),
            patch("app.services.storage_service.urlopen", return_value=self.response()) as urlopen,
        ):
            upload_object("floorplans", "ground.svg", b"<svg/>", "image/svg+xml")

        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer test-service-role-key")
        self.assertNotIn("test-service-role-key", request.full_url)
        self.assertEqual(request.get_header("X-upsert"), "true")


if __name__ == "__main__":
    unittest.main()
