import os
import time
import unittest
from unittest.mock import patch


class InternationalizationTests(unittest.TestCase):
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
        self.app.testing = True
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session.update(
                user_id=1,
                username="admin",
                full_name="Test Administrator",
                role="ADMIN",
                _session_version=1,
                _checked_at=time.time(),
                _csrf="test-token",
            )

    def tearDown(self):
        self.environment.stop()

    def test_language_preference_is_csrf_protected_and_translates_account_page(self):
        user = {
            "username": "admin",
            "full_name": "Test Administrator",
            "role": "ADMIN",
            "created_at": None,
            "last_login_at": None,
        }
        with (
            patch("app.routes.account.query_one", return_value=user),
            patch("app.routes.account.query_all", return_value=[]),
            patch("app.routes.account.audit"),
        ):
            response = self.client.post(
                "/account/language",
                data={"_csrf": "test-token", "language": "af"},
                follow_redirects=True,
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'<html lang="af">', response.data)
        self.assertIn("Kontrolepaneel".encode(), response.data)
        self.assertIn("Stoor taal".encode(), response.data)

    def test_language_preference_rejects_invalid_values_and_missing_csrf(self):
        bad_language = self.client.post(
            "/account/language", data={"_csrf": "test-token", "language": "fr"}
        )
        missing_csrf = self.client.post("/account/language", data={"language": "af"})

        self.assertEqual(bad_language.status_code, 400)
        self.assertEqual(missing_csrf.status_code, 400)

    def test_combined_stylesheet_preserves_order_and_uses_immutable_cache(self):
        response = self.client.get("/assets/app.bundle.css")
        content = response.get_data(as_text=True)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.mimetype.startswith("text/css"))
        self.assertEqual(
            response.headers["Cache-Control"], "public, max-age=31536000, immutable"
        )
        self.assertLess(content.index("/* design-system.css */"), content.index("/* app.css */"))
        self.assertLess(content.index("/* app.css */"), content.index("/* dashboard.css */"))
        self.assertLess(content.index("/* dashboard.css */"), content.index("/* mobile.css */"))
        self.assertLess(content.index("/* mobile.css */"), content.index("/* mobile-app.css */"))
        self.assertIn("color-scheme: light;", content)
        self.assertNotIn("@media (prefers-color-scheme: dark)", content)
        for old_breakpoint in ("max-width: 1000px", "max-width: 920px", "max-width: 650px", "max-width: 560px", "max-width: 480px"):
            self.assertNotIn(old_breakpoint, content)


if __name__ == "__main__":
    unittest.main()