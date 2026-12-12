import json
import logging
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from app.db import (
    DatabaseConfigurationError,
    get_connection,
    translate_sql_for_supabase,
)


class SupabaseDatabaseTests(unittest.TestCase):
    def test_app_imports_on_vercel_without_dotenv(self):
        environment = {**os.environ, "VERCEL": "1"}
        result = subprocess.run(
            [sys.executable, "-c", "import sys; sys.modules['dotenv'] = None; import app"],
            cwd=Path(__file__).parents[1],
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_structured_logs_redact_configured_secrets(self):
        from app import StructuredLogFormatter

        secret = "unit-test-database-password-never-log-this"
        with patch.dict(os.environ, {"SUPABASE_DB_URL": secret}):
            record = logging.LogRecord(
                "app", logging.ERROR, __file__, 1, f"Database failure: {secret}", (), None
            )
            formatted = StructuredLogFormatter().format(record)

        self.assertNotIn(secret, formatted)
        self.assertIn("[REDACTED]", json.loads(formatted)["message"])

    def test_production_requires_secure_session_cookie(self):
        from app import create_app

        with (
            patch.dict(
                os.environ,
                {
                    "APP_ENV": "production",
                    "FLASK_SECRET_KEY": "a-very-strong-test-secret-key-for-unit-tests",
                    "DATABASE_BACKEND": "supabase",
                    "SUPABASE_DB_URL": "postgresql://user:pw@pooler.example:6543/postgres",
                    "SESSION_COOKIE_SECURE": "false",
                    "APP_BASE_URL": "https://maintenance.example",
                },
            ),
            self.assertRaisesRegex(RuntimeError, "SESSION_COOKIE_SECURE"),
        ):
            create_app()

    def test_production_requires_https_base_url(self):
        from app import create_app

        base_env = {
            "APP_ENV": "production",
            "FLASK_SECRET_KEY": "a-very-strong-test-secret-key-for-unit-tests",
            "DATABASE_BACKEND": "supabase",
            "SUPABASE_DB_URL": "postgresql://user:pw@pooler.example:6543/postgres",
            "SESSION_COOKIE_SECURE": "true",
        }
        for base_url in ("", "http://maintenance.example", "https://"):
            with (
                self.subTest(base_url=base_url),
                patch.dict(os.environ, {**base_env, "APP_BASE_URL": base_url}),
                self.assertRaisesRegex(RuntimeError, "APP_BASE_URL"),
            ):
                create_app()

    def test_production_accepts_secure_cookie_and_https_base_url(self):
        from app import create_app

        with patch.dict(
            os.environ,
            {
                "APP_ENV": "production",
                "FLASK_SECRET_KEY": "a-very-strong-test-secret-key-for-unit-tests",
                "DATABASE_BACKEND": "supabase",
                "SUPABASE_DB_URL": "postgresql://user:pw@pooler.example:6543/postgres",
                "SUPABASE_URL": "https://project.supabase.co",
                "SUPABASE_ANON_KEY": "test-public-anon-key",
                "SUPABASE_SERVICE_ROLE_KEY": "test-service-role-key",
                "SESSION_COOKIE_SECURE": "true",
                "APP_BASE_URL": "https://maintenance.example",
            },
        ):
            flask_app = create_app()
        self.assertTrue(flask_app.config["SESSION_COOKIE_SECURE"])

    def test_production_requires_supabase_storage_credentials(self):
        from app import create_app

        environment = {
            "APP_ENV": "production",
            "FLASK_SECRET_KEY": "a-very-strong-test-secret-key-for-unit-tests",
            "DATABASE_BACKEND": "supabase",
            "SUPABASE_DB_URL": "postgresql://user:pw@pooler.example:6543/postgres",
            "SUPABASE_URL": "",
            "SUPABASE_SERVICE_ROLE_KEY": "",
            "SESSION_COOKIE_SECURE": "true",
            "APP_BASE_URL": "https://maintenance.example",
        }
        with (
            patch.dict(os.environ, environment),
            self.assertRaisesRegex(RuntimeError, "SUPABASE_URL, SUPABASE_ANON_KEY"),
        ):
            create_app()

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
            SET failed_attempts = CASE WHEN failed_attempts < 1000 THEN failed_attempts + 1 ELSE 1000 END,
                locked_until = NULL
            WHERE user_id = ?
            """
        )

        self.assertEqual(translated.count("%s"), 1)
        self.assertIn("locked_until = NULL", translated)

    def test_admin_bootstrap_advisory_lock_is_translated(self):
        translated = translate_sql_for_supabase("SELECT pg_advisory_xact_lock(?)")

        self.assertIn("PG_ADVISORY_XACT_LOCK", translated.upper())
        self.assertEqual(translated.count("%s"), 1)

    def test_dual_backend_migrations_rank_latest_condition_and_align_image_provider(self):
        project = Path(__file__).parents[1]
        supabase = (
            project / "supabase" / "migrations" / "20261211104600_production_readiness.sql"
        ).read_text(encoding="utf-8")
        sql_server = (project / "scripts" / "migrate_production_readiness.py").read_text(
            encoding="utf-8"
        )
        workflows = (project / "scripts" / "migrate_room_workflows.py").read_text(encoding="utf-8")

        for migration in (supabase, sql_server):
            self.assertIn("ROW_NUMBER() OVER", migration)
            self.assertIn("ORDER BY submitted_at DESC, check_id DESC", migration)
        supabase_storage = (
            project / "supabase" / "migrations" / "20261211140600_supabase_storage.sql"
        ).read_text(encoding="utf-8")
        sql_server_storage = (project / "scripts" / "migrate_supabase_storage.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("storage_provider IN ('local', 'supabase')", supabase_storage)
        self.assertIn("storage_provider IN ('local', 'supabase')", sql_server_storage)
        self.assertIn("occupant_name nvarchar(500)", workflows)
        self.assertIn("ADD COLUMN IF NOT EXISTS session_version", supabase)
        self.assertIn("COL_LENGTH('dbo.users', 'session_version')", sql_server)

    def test_supabase_backend_requires_a_connection_uri(self):
        with patch.dict(
            os.environ,
            {"DATABASE_BACKEND": "supabase", "SUPABASE_DB_URL": ""},
        ):
            with self.assertRaises(DatabaseConfigurationError):
                get_connection()

    def test_missing_pyodbc_raises_clear_configuration_error_for_mssql(self):
        import app.db as db_module

        with (
            patch.object(db_module, "pyodbc", None),
            patch.dict(
                os.environ,
                {"DATABASE_BACKEND": "mssql"},
            ),
        ):
            with self.assertRaises(DatabaseConfigurationError):
                db_module.get_connection()

    def test_supabase_backend_uses_ssl_connection_uri(self):
        uri = "postgresql://user:password@pooler.example:6543/postgres"
        with (
            patch.dict(
                os.environ,
                {
                    "DATABASE_BACKEND": "supabase",
                    "SUPABASE_DB_URL": uri,
                    "SUPABASE_DB_TIMEOUT": "30",
                },
            ),
            patch("app.db.psycopg.connect") as connect,
        ):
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
            live = client.get("/livez")
            self.assertEqual(live.status_code, 200)
            self.assertEqual(live.get_json(), {"status": "ok"})
            with patch("app.query_one", return_value={"ok": 1}):
                resp = client.get("/readyz")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(resp.headers.get("X-Frame-Options"), "SAMEORIGIN")
            self.assertIn("max-age=", resp.headers.get("Strict-Transport-Security", ""))
            self.assertEqual(resp.headers.get("Cache-Control"), "private, no-store")


if __name__ == "__main__":
    unittest.main()
