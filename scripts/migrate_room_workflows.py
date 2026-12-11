"""Add room details, signed check fields, and inventory descriptions."""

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
                IF COL_LENGTH('dbo.locations', 'occupant_name') IS NULL
                    ALTER TABLE dbo.locations ADD occupant_name nvarchar(500) NULL;

                IF COL_LENGTH('dbo.item_types', 'description') IS NULL
                    ALTER TABLE dbo.item_types ADD description nvarchar(500) NULL;

                IF COL_LENGTH('dbo.checks', 'inspector_name') IS NULL
                    ALTER TABLE dbo.checks ADD inspector_name nvarchar(100) NULL;
                IF COL_LENGTH('dbo.checks', 'inspector_signature') IS NULL
                    ALTER TABLE dbo.checks ADD inspector_signature varbinary(max) NULL;
                IF COL_LENGTH('dbo.checks', 'witness_name') IS NULL
                    ALTER TABLE dbo.checks ADD witness_name nvarchar(100) NULL;
                IF COL_LENGTH('dbo.checks', 'witness_signature') IS NULL
                    ALTER TABLE dbo.checks ADD witness_signature varbinary(max) NULL;

                """
            )
    except pyodbc.Error as exc:
        print(f"Room workflow migration failed: {exc}", file=sys.stderr)
        return 1

    print("Room metadata, signed check fields, and inventory descriptions are ready.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
