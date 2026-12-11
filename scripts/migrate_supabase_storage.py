"""Allow check images to reference private Supabase Storage objects on SQL Server."""

import sys

from app.db import database_backend, transaction


def main() -> int:
    if database_backend() != "mssql":
        print(
            "This migration is for SQL Server; use "
            "supabase\\migrations\\20261211140600_supabase_storage.sql for Supabase.",
            file=sys.stderr,
        )
        return 1
    try:
        import pyodbc
    except ImportError:
        print(
            "SQL Server migrations require pyodbc; install requirements-mssql.txt.",
            file=sys.stderr,
        )
        return 1

    try:
        with transaction() as cursor:
            cursor.execute(
                """
                IF OBJECT_ID('dbo.check_images', 'U') IS NULL
                    THROW 50001, 'Run migrate_check_images before this migration.', 1;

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
                    ADD CONSTRAINT CK_check_images_provider_v2
                    CHECK (storage_provider IN ('local', 'supabase'));
                """
            )
    except pyodbc.Error as exc:
        print(f"Supabase Storage migration failed: {exc}", file=sys.stderr)
        return 1

    print("Check image records can now reference local or Supabase Storage.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
