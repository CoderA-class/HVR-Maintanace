"""Copy the existing SQL Server application data into an empty Supabase schema."""

import sys

from app.db import DB_ERROR_TYPES, get_connection

TABLES = (
    "roles",
    "sections",
    "location_types",
    "condition_states",
    "users",
    "floors",
    "condition_items",
    "inspection_items",
    "item_types",
    "locations",
    "checks",
    "tickets",
    "location_inventory",
    "check_condition_results",
    "check_inventory_results",
    "inspection_results",
    "attachments",
    "audit_log",
    "check_images",
    "room_presence",
    "ticket_comments",
    "settings",
)

IDENTITIES = {
    "attachments": "attachment_id",
    "audit_log": "audit_id",
    "check_images": "image_id",
    "checks": "check_id",
    "condition_items": "condition_item_id",
    "floors": "floor_id",
    "inspection_items": "inspection_item_id",
    "item_types": "item_type_id",
    "locations": "location_id",
    "location_types": "location_type_id",
    "room_presence": "presence_id",
    "sections": "section_id",
    "ticket_comments": "comment_id",
    "tickets": "ticket_id",
    "users": "user_id",
}
MIGRATION_ERRORS = (*DB_ERROR_TYPES, RuntimeError, ValueError)


def _identifier(name: str) -> str:
    if not name.replace("_", "").isalnum():
        raise ValueError(f"Unexpected database identifier: {name}")
    return f'"{name}"'


def _copy_table(source_cursor, target_cursor, table: str) -> int:
    source_cursor.execute(f"SELECT * FROM dbo.{table}")
    columns = [description[0] for description in source_cursor.description]
    quoted_columns = ", ".join(_identifier(column) for column in columns)
    placeholders = ", ".join("%s" for _ in columns)
    insert = f"INSERT INTO dbo.{_identifier(table)} ({quoted_columns}) VALUES ({placeholders})"
    copied = 0
    while True:
        rows = source_cursor.fetchmany(500)
        if not rows:
            break
        normalized = [
            tuple(int(value) if isinstance(value, bool) else value for value in row) for row in rows
        ]
        target_cursor.executemany(insert, normalized)
        copied += len(rows)
    return copied


def _reset_identity_sequences(cursor) -> None:
    for table, column in IDENTITIES.items():
        cursor.execute(
            f"""
            SELECT setval(
                pg_get_serial_sequence(%s, %s),
                COALESCE(MAX({_identifier(column)}), 1),
                COUNT(*) > 0
            )
            FROM dbo.{_identifier(table)}
            """,
            (f"dbo.{table}", column),
        )


def main() -> int:
    source = target = None
    try:
        source = get_connection(backend="mssql")
        target = get_connection(backend="supabase")
        source_cursor = source.cursor()
        target_cursor = target.cursor()

        for table in TABLES:
            target_cursor.execute(f"SELECT EXISTS (SELECT 1 FROM dbo.{_identifier(table)} LIMIT 1)")
            if target_cursor.fetchone()[0]:
                raise RuntimeError(
                    "Supabase tables must be empty before the initial data copy; "
                    f"dbo.{table} already contains rows."
                )

        copied_counts = {}
        for table in TABLES:
            copied_counts[table] = _copy_table(source_cursor, target_cursor, table)
        _reset_identity_sequences(target_cursor)
        target.commit()

        print("SQL Server data copied to Supabase:")
        for table, count in copied_counts.items():
            print(f"  dbo.{table}: {count}")
        return 0
    except MIGRATION_ERRORS as exc:
        if target is not None:
            target.rollback()
        print(f"Supabase data migration failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if source is not None:
            source.close()
        if target is not None:
            target.close()


if __name__ == "__main__":
    sys.exit(main())
