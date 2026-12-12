import os
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

from werkzeug.security import check_password_hash


class AdminBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(
            os.environ,
            {
                "FLASK_SECRET_KEY": "a-very-strong-test-secret-key-for-unit-tests",
                "DATABASE_BACKEND": "supabase",
                "SUPABASE_DB_URL": "postgresql://user:pw@pooler.example:6543/postgres",
                "ADMIN_BOOTSTRAP_TOKEN": "a-long-random-admin-bootstrap-token-for-tests",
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

    def test_setup_page_requires_a_long_configured_token(self):
        with patch.dict(self.app.config, {"ADMIN_BOOTSTRAP_TOKEN": "too-short"}):
            response = self.client.get("/setup-admin")

        self.assertEqual(response.status_code, 404)

    def test_setup_page_renders_without_caching_when_no_admin_exists(self):
        with patch("app.routes.auth.query_one", return_value=None):
            response = self.client.get("/setup-admin")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Create administrator", response.get_data(as_text=True))
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")

    def test_invalid_token_does_not_query_or_write_the_database(self):
        with (
            patch("app.routes.auth.query_one") as query_one,
            patch("app.routes.auth.transaction") as transaction,
        ):
            response = self.client.post(
                "/setup-admin",
                data={"_csrf": self.csrf_token, "bootstrap_token": "wrong"},
            )

        self.assertEqual(response.status_code, 403)
        self.assertIn("Setup code is incorrect", response.get_data(as_text=True))
        query_one.assert_not_called()
        transaction.assert_not_called()

    def test_existing_admin_disables_setup_page(self):
        with patch("app.routes.auth.query_one", return_value={"found": 1}):
            response = self.client.get("/setup-admin")

        self.assertEqual(response.status_code, 404)

    def test_creates_first_admin_with_a_password_hash(self):
        cursor = Mock()
        cursor.fetchone.side_effect = [(1,), None, None]
        form = {
            "_csrf": self.csrf_token,
            "bootstrap_token": os.environ["ADMIN_BOOTSTRAP_TOKEN"],
            "username": "first-admin",
            "full_name": "First Administrator",
            "password": "correct-horse-battery-staple",
            "password_confirm": "correct-horse-battery-staple",
        }
        with (
            patch("app.routes.auth.query_one", return_value=None),
            patch("app.routes.auth.database_backend", return_value="supabase"),
            patch("app.routes.auth.transaction", return_value=nullcontext(cursor)),
        ):
            response = self.client.post("/setup-admin", data=form)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login")
        insert = next(
            call for call in cursor.execute.call_args_list if "INSERT INTO dbo.users" in call.args[0]
        )
        self.assertEqual(insert.args[1], "first-admin")
        self.assertTrue(check_password_hash(insert.args[2], form["password"]))
        self.assertEqual(insert.args[3:], ("First Administrator", 1))

    def test_rechecks_for_admin_inside_transaction(self):
        cursor = Mock()
        cursor.fetchone.side_effect = [(1,), (1,)]
        form = {
            "_csrf": self.csrf_token,
            "bootstrap_token": os.environ["ADMIN_BOOTSTRAP_TOKEN"],
            "username": "first-admin",
            "full_name": "First Administrator",
            "password": "correct-horse-battery-staple",
            "password_confirm": "correct-horse-battery-staple",
        }
        with (
            patch("app.routes.auth.query_one", return_value=None),
            patch("app.routes.auth.database_backend", return_value="supabase"),
            patch("app.routes.auth.transaction", return_value=nullcontext(cursor)),
        ):
            response = self.client.post("/setup-admin", data=form)

        self.assertEqual(response.status_code, 404)
        self.assertFalse(
            any("INSERT INTO dbo.users" in call.args[0] for call in cursor.execute.call_args_list)
        )


if __name__ == "__main__":
    unittest.main()