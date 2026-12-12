import os
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch

from werkzeug.security import generate_password_hash


class LoginFlowTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(
            os.environ,
            {
                "FLASK_SECRET_KEY": "a-very-strong-test-secret-key-for-unit-tests",
                "DATABASE_BACKEND": "supabase",
                "SUPABASE_DB_URL": "postgresql://user:pw@pooler.example:6543/postgres",
            },
        )
        self.environment.start()
        from app import create_app

        self.app = create_app()
        self.client = self.app.test_client()
        self.client.get("/login")
        with self.client.session_transaction() as session:
            self.csrf_token = session["_csrf"]

    def tearDown(self):
        self.environment.stop()

    def test_bad_credentials_redirect_and_render_flash_message(self):
        with (
            patch("app.routes.auth._find_user", return_value=None),
            patch("app.routes.auth._audit"),
        ):
            response = self.client.post(
                "/login",
                data={
                    "_csrf": self.csrf_token,
                    "username": "unknown",
                    "password": "incorrect",
                    "next": "/rooms",
                },
            )

        self.assertEqual(response.status_code, 302)
        target = urlparse(response.headers["Location"])
        self.assertEqual(target.path, "/login")
        self.assertEqual(parse_qs(target.query).get("next"), ["/rooms"])
        page = self.client.get(response.headers["Location"])
        self.assertEqual(page.status_code, 200)
        markup = page.get_data(as_text=True)
        self.assertIn("Wrong username or password.", markup)
        self.assertIn('class="toast toast-error login-message bad" role="alert"', markup)

    def test_login_page_uses_simple_layout_and_core_accessibility_controls(self):
        response = self.client.get("/login")

        self.assertEqual(response.status_code, 200)
        markup = response.get_data(as_text=True)
        self.assertIn('class="login-page"', markup)
        self.assertIn('aria-labelledby="login-title"', markup)
        self.assertIn('id="caps-lock-warning"', markup)
        self.assertNotIn('class="login-brand-panel"', markup)

    def test_validation_summary_displays_message_text_not_dom_element(self):
        app_script = (Path(__file__).parents[1] / "public" / "static" / "JS" / "app.js").read_text(
            encoding="utf-8"
        )

        self.assertIn("link.textContent = `${label}: ${message.textContent}`;", app_script)
        self.assertIn("return `Enter your ${label.toLowerCase()}.`;", app_script)
        self.assertNotIn("link.textContent = `${label}: ${message}`;", app_script)

    def test_login_uses_native_validation_without_custom_error_summary(self):
        app_script = (Path(__file__).parents[1] / "public" / "static" / "JS" / "app.js").read_text(
            encoding="utf-8"
        )

        self.assertIn("if (form?.matches('.login-form')) return;", app_script)

    def test_request_limit_allows_four_five_megabyte_images(self):
        self.assertEqual(self.app.config["MAX_CONTENT_LENGTH"], 24 * 1024 * 1024)

    def test_expired_session_message_is_rendered_as_a_flash(self):
        response = self.client.post("/login", data={"username": "tester"})

        self.assertEqual(response.status_code, 302)
        page = self.client.get(response.headers["Location"])
        self.assertIn("Your session expired. Please try again.", page.get_data(as_text=True))

    def test_non_ascii_csrf_token_returns_expired_session_instead_of_server_error(self):
        response = self.client.post("/login", data={"_csrf": "é"})

        self.assertEqual(response.status_code, 302)
        page = self.client.get(response.headers["Location"])
        self.assertIn("Your session expired. Please try again.", page.get_data(as_text=True))

    def test_successful_login_uses_requested_local_destination(self):
        user = {
            "user_id": 7,
            "username": "tester",
            "full_name": "Test User",
            "password_hash": generate_password_hash("correct-password"),
            "is_active": True,
            "is_locked": False,
            "role": "STAFF",
        }
        with (
            patch("app.routes.auth._find_user", return_value=user),
            patch("app.routes.auth.execute"),
            patch("app.routes.auth._audit"),
        ):
            response = self.client.post(
                "/login",
                data={
                    "_csrf": self.csrf_token,
                    "username": "tester",
                    "password": "correct-password",
                    "next": "/rooms",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/rooms")

    def test_successful_login_rejects_control_characters_in_next(self):
        user = {
            "user_id": 7,
            "username": "tester",
            "full_name": "Test User",
            "password_hash": generate_password_hash("correct-password"),
            "is_active": True,
            "role": "STAFF",
        }
        with (
            patch("app.routes.auth._find_user", return_value=user),
            patch("app.routes.auth.execute"),
            patch("app.routes.auth._audit"),
        ):
            response = self.client.post(
                "/login",
                data={
                    "_csrf": self.csrf_token,
                    "username": "tester",
                    "password": "correct-password",
                    "next": "/rooms\nmalicious",
                },
            )

        self.assertEqual(response.headers["Location"], "/dashboard")

    def test_login_failures_do_not_lock_out_the_account(self):
        user = {
            "user_id": 7,
            "username": "tester",
            "full_name": "Test User",
            "password_hash": generate_password_hash("correct-password"),
            "is_active": True,
            "failed_attempts": 0,
            "session_version": 1,
            "role": "STAFF",
        }
        with (
            patch("app.routes.auth._find_user", return_value=user),
            patch("app.routes.auth.execute"),
            patch("app.routes.auth._audit"),
        ):
            for _ in range(6):
                response = self.client.post(
                    "/login",
                    data={"_csrf": self.csrf_token, "username": "tester", "password": "wrong"},
                )
                self.assertEqual(response.status_code, 302)

        self.assertNotIn("15 minutes", response.headers.get("Location", ""))

    def test_repeated_login_attempts_are_rate_limited_for_an_account(self):
        responses = [self.client.post("/login", data={"username": "tester"}) for _ in range(11)]

        self.assertEqual(responses[-1].status_code, 429)
        self.assertGreater(int(responses[-1].headers["Retry-After"]), 0)
        self.assertIn("Wait a moment", responses[-1].get_data(as_text=True))

    def test_different_users_sharing_an_ip_do_not_share_the_login_attempt_limit(self):
        responses = [
            self.client.post("/login", data={"username": f"user-{index}"}) for index in range(11)
        ]

        self.assertTrue(all(response.status_code != 429 for response in responses))


if __name__ == "__main__":
    unittest.main()
