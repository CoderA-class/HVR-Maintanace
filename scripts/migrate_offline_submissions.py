"""Add idempotency keys for queued offline checks and problem reports."""

import sys

from app.db import database_backend, transaction


def main() -> int:
    if database_backend() != "mssql":
        print(
            "This migration is for SQL Server; use supabase\\schema.sql for Supabase.",
            file=sys.stderr,
        )
        return 1
    try:
        import pyodbc
    except ImportError:
        print(
            "SQL Server migrations require pyodbc; install requirements-mssql.txt.", file=sys.stderr
        )
        return 1
    try:
        with transaction() as cursor:
            cursor.execute(
                """
                IF COL_LENGTH('dbo.checks', 'offline_submission_id') IS NULL
                    ALTER TABLE dbo.checks ADD offline_submission_id char(36) NULL;
                """
            )

            cursor.execute(
                """
                IF COL_LENGTH('dbo.tickets', 'offline_submission_id') IS NULL
                    ALTER TABLE dbo.tickets ADD offline_submission_id char(36) NULL;
                """
            )

            cursor.execute(
                """
                IF NOT EXISTS (
                    SELECT 1 FROM sys.indexes
                    WHERE object_id = OBJECT_ID('dbo.checks')
                      AND name = 'UX_checks_offline_submission_id'
                )
                    CREATE UNIQUE INDEX UX_checks_offline_submission_id
                        ON dbo.checks (offline_submission_id)
                        WHERE offline_submission_id IS NOT NULL;
                """
            )

            cursor.execute(
                """
                IF NOT EXISTS (
                    SELECT 1 FROM sys.indexes
                    WHERE object_id = OBJECT_ID('dbo.tickets')
                      AND name = 'UX_tickets_offline_submission_id'
                )
                    CREATE UNIQUE INDEX UX_tickets_offline_submission_id
                        ON dbo.tickets (offline_submission_id)
                        WHERE offline_submission_id IS NOT NULL;
                """
            )
    except pyodbc.Error as exc:
        print(f"Offline submission migration failed: {exc}", file=sys.stderr)
        return 1

    print("Offline submission keys are ready.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
