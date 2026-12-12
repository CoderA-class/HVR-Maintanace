"""Align image storage checks and latest condition-status selection on SQL Server."""

import sys

from app.db import database_backend, transaction


def main() -> int:
    if database_backend() != "mssql":
        print(
            "This migration is for SQL Server; use supabase\\migrations\\20261211104600_production_readiness.sql for Supabase.",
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
                IF OBJECT_ID('dbo.check_images', 'U') IS NULL
                    THROW 50001, 'Run migrate_check_images before this migration.', 1;
                IF COL_LENGTH('dbo.users', 'session_version') IS NULL
                    ALTER TABLE dbo.users ADD session_version int NOT NULL
                        CONSTRAINT DF_users_session_version DEFAULT (1);
                IF COL_LENGTH('dbo.locations', 'occupant_name') IS NOT NULL
                   AND EXISTS (
                       SELECT 1 FROM sys.columns
                       WHERE object_id = OBJECT_ID('dbo.locations')
                         AND name = 'occupant_name' AND max_length < 1000
                   )
                    ALTER TABLE dbo.locations ALTER COLUMN occupant_name nvarchar(500) NULL;

                DECLARE @constraint_name sysname;
                DECLARE @drop_sql nvarchar(max);
                SELECT TOP (1) @constraint_name = name
                FROM sys.check_constraints
                WHERE parent_object_id = OBJECT_ID('dbo.check_images')
                  AND definition LIKE '%storage_provider%';
                WHILE @constraint_name IS NOT NULL
                BEGIN
                    SET @drop_sql = N'ALTER TABLE dbo.check_images DROP CONSTRAINT '
                        + QUOTENAME(@constraint_name);
                    EXEC sp_executesql @drop_sql;
                    SET @constraint_name = NULL;
                    SELECT TOP (1) @constraint_name = name
                    FROM sys.check_constraints
                    WHERE parent_object_id = OBJECT_ID('dbo.check_images')
                      AND definition LIKE '%storage_provider%';
                END;
                ALTER TABLE dbo.check_images
                    ADD CONSTRAINT CK_check_images_provider
                        CHECK (storage_provider IN ('local', 'supabase'));
                """
            )
            cursor.execute(
                """
                CREATE OR ALTER VIEW dbo.vw_location_status AS
                WITH ranked_conditions AS (
                    SELECT location_id, check_id, submitted_at,
                           ROW_NUMBER() OVER (
                               PARTITION BY location_id
                               ORDER BY submitted_at DESC, check_id DESC
                           ) AS row_number
                    FROM dbo.checks
                    WHERE status = 'SUBMITTED' AND check_type = 'CONDITION'
                ),
                last_condition AS (
                    SELECT location_id, check_id, submitted_at
                    FROM ranked_conditions
                    WHERE row_number = 1
                ),
                worst AS (
                    SELECT lc.location_id, MAX(cs.severity) AS severity
                    FROM last_condition lc
                    JOIN dbo.check_condition_results r ON r.check_id = lc.check_id
                    JOIN dbo.condition_states cs ON cs.state_id = r.state_id
                    GROUP BY lc.location_id
                ),
                open_tickets AS (
                    SELECT location_id, COUNT(*) AS n
                    FROM dbo.tickets
                    WHERE status IN ('OPEN', 'IN_PROGRESS')
                    GROUP BY location_id
                ),
                last_any AS (
                    SELECT location_id, MAX(submitted_at) AS last_check_at
                    FROM dbo.checks
                    WHERE status = 'SUBMITTED'
                    GROUP BY location_id
                )
                SELECT l.location_id,
                       l.code,
                       la.last_check_at,
                       CASE
                           WHEN COALESCE(w.severity, 0) >= 2 THEN 'bad'
                           WHEN lc.submitted_at IS NULL
                                OR lc.submitted_at < DATEADD(day, -190, SYSUTCDATETIME())
                               THEN 'stale'
                           WHEN COALESCE(w.severity, 0) = 1 OR COALESCE(t.n, 0) > 0 THEN 'warn'
                           ELSE 'ok'
                       END AS status
                FROM dbo.locations l
                LEFT JOIN last_condition lc ON lc.location_id = l.location_id
                LEFT JOIN worst w ON w.location_id = l.location_id
                LEFT JOIN open_tickets t ON t.location_id = l.location_id
                LEFT JOIN last_any la ON la.location_id = l.location_id
                WHERE l.is_active = 1;
                """
            )
    except pyodbc.Error as exc:
        print(f"Production-readiness migration failed: {exc}", file=sys.stderr)
        return 1

    print("Image storage checks and active-location status view are aligned.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
