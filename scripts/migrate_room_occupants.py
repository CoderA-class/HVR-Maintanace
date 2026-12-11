"""Expand room occupant names to support multiple assigned people."""

import sys

from app.db import database_backend, transaction


def main() -> int:
    if database_backend() != "mssql":
        print(
            "This migration is for SQL Server; use supabase\\migrations\\20261209235200_room_occupants.sql for Supabase.",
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
                ELSE
                    ALTER TABLE dbo.locations ALTER COLUMN occupant_name nvarchar(500) NULL;
                """
            )
    except pyodbc.Error as exc:
        print(f"Room occupant migration failed: {exc}", file=sys.stderr)
        return 1

    print("Room occupant names now support multiple assigned people.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
