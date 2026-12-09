import os
import unittest
from unittest.mock import patch

from app.db import (
    DatabaseConfigurationError,
    get_connection,
    translate_sql_for_supabase,
)


class SupabaseDatabaseTests(unittest.TestCase):
    def test_select_top_and_placeholders_are_translated(self):
        translated = translate_sql_for_supabase(
            "SELECT TOP 10 name FROM dbo.users WHERE username = '?' AND user_id = ?"
        )

        self.assertIn("LIMIT 10", translated)
        self.assertIn("username = '?'", translated)
        self.assertIn("user_id = %s", translated)

    def test_insert_output_and_utc_dateadd_are_translated(self):
        translated = translate_sql_for_supabase(
            """
            INSERT INTO dbo.checks (submitted_at)
            OUTPUT INSERTED.check_id
            VALUES (DATEADD(MINUTE, ?, SYSUTCDATETIME()))
            """
        )

        self.assertIn("RETURNING check_id", translated)
        self.assertIn("INTERVAL '1 MINUTE'", translated.upper())
        self.assertNotIn("SYSUTCDATETIME", translated.upper())

    def test_lock_hints_and_merge_are_translated(self):
        translated = translate_sql_for_supabase(
            """
            MERGE dbo.location_inventory AS target
            USING (SELECT ? AS location_id, ? AS item_type_id, ? AS qty) AS source
            ON target.location_id = source.location_id
               AND target.item_type_id = source.item_type_id
            WHEN MATCHED THEN UPDATE SET expected_qty = source.qty
            WHEN NOT MATCHED THEN
                INSERT (location_id, item_type_id, expected_qty)
                VALUES (source.location_id, source.item_type_id, source.qty)
            """
        )

        self.assertIn("MERGE INTO dbo.location_inventory", translated)
        self.assertEqual(translated.count("%s"), 3)

    def test_auth_lockout_update_is_translated(self):
        translated = translate_sql_for_supabase(
            """
            UPDATE dbo.users
            SET failed_attempts = CASE WHEN failed_attempts + 1 >= ? THEN 0 ELSE failed_attempts + 1 END,
                locked_until = CASE WHEN failed_attempts + 1 >= ?
                                    THEN DATEADD(MINUTE, ?, SYSUTCDATETIME())
                                    ELSE locked_until END
            WHERE user_id = ?
            """
        )

        self.assertEqual(translated.count("%s"), 4)
        self.assertIn("INTERVAL '1 MINUTE'", translated.upper())
        self.assertNotIn("SYSUTCDATETIME", translated.upper())

    def test_supabase_backend_requires_a_connection_uri(self):
        with patch.dict(
            os.environ,
            {"DATABASE_BACKEND": "supabase", "SUPABASE_DB_URL": ""},
        ):
            with self.assertRaises(DatabaseConfigurationError):
                get_connection()

    def test_missing_pyodbc_raises_clear_configuration_error_for_mssql(self):
        import app.db as db_module

        with patch.object(db_module, "pyodbc", None), patch.dict(
            os.environ,
            {"DATABASE_BACKEND": "mssql"},
        ):
            with self.assertRaises(DatabaseConfigurationError):
                db_module.get_connection()

    def test_supabase_backend_uses_ssl_connection_uri(self):
        uri = "postgresql://user:password@pooler.example:6543/postgres"
        with patch.dict(
            os.environ,
            {
                "DATABASE_BACKEND": "supabase",
                "SUPABASE_DB_URL": uri,
                "SUPABASE_DB_TIMEOUT": "30",
            },
        ), patch("app.db.psycopg.connect") as connect:
            get_connection()

        connect.assert_called_once_with(
            uri,
            connect_timeout=30,
            sslmode="require",
            prepare_threshold=None,
        )

    def test_app_security_headers_and_healthz(self):
        from app import create_app

        with patch.dict(
            os.environ,
            {
                "FLASK_SECRET_KEY": "a-very-strong-test-secret-key-for-unit-tests",
                "DATABASE_BACKEND": "supabase",
                "SUPABASE_DB_URL": "postgresql://user:pw@pooler.example:6543/postgres",
                "SESSION_COOKIE_SECURE": "true",
                "BEHIND_PROXY": "true",
            },
        ):
            flask_app = create_app()
            self.assertTrue(flask_app.config["SESSION_COOKIE_SECURE"])
            self.assertTrue(flask_app.config["SESSION_COOKIE_HTTPONLY"])
            self.assertEqual(flask_app.config["SESSION_COOKIE_SAMESITE"], "Lax")
            client = flask_app.test_client()
            with patch("app.query_one", return_value={"ok": 1}):
                resp = client.get("/healthz")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(resp.headers.get("X-Frame-Options"), "SAMEORIGIN")
            self.assertIn("max-age=", resp.headers.get("Strict-Transport-Security", ""))
            self.assertEqual(resp.headers.get("Cache-Control"), "private, no-store")


if __name__ == "__main__":
    unittest.main()
