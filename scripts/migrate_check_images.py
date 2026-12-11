"""Create the SQL Server metadata table for check photo attachments."""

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
                IF OBJECT_ID('dbo.check_images', 'U') IS NULL
                BEGIN
                    CREATE TABLE dbo.check_images (
                        image_id bigint IDENTITY(1,1) NOT NULL
                            CONSTRAINT PK_check_images PRIMARY KEY,
                        check_id bigint NOT NULL,
                        storage_provider varchar(16) NOT NULL,
                        storage_path nvarchar(512) NOT NULL,
                        file_name nvarchar(255) NOT NULL,
                        content_type varchar(100) NOT NULL,
                        size_bytes int NOT NULL,
                        created_at datetime2(0) NOT NULL
                            CONSTRAINT DF_check_images_created_at DEFAULT SYSUTCDATETIME(),
                        CONSTRAINT FK_check_images_checks FOREIGN KEY (check_id)
                            REFERENCES dbo.checks(check_id) ON DELETE CASCADE,
                        CONSTRAINT CK_check_images_provider
                            CHECK (storage_provider IN ('local', 'supabase')),
                        CONSTRAINT CK_check_images_size CHECK (size_bytes > 0)
                    );

                    CREATE INDEX IX_check_images_check_id
                        ON dbo.check_images (check_id, image_id);
                END
                """
            )
    except pyodbc.Error as exc:
        print(f"Check image migration failed: {exc}", file=sys.stderr)
        return 1

    print("Check image metadata table is ready.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
