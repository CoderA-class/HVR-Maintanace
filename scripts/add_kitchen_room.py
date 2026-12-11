"""Add the room declared in public/static/kitchen.svg to the database.

Run from the project root:

    python -m scripts.add_kitchen_room
"""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from app.db import DB_ERROR_TYPES, close_pool, transaction

KITCHEN_FLOORPLAN = Path(__file__).resolve().parent.parent / "public" / "static" / "kitchen.svg"


def read_kitchen_room(path: Path = KITCHEN_FLOORPLAN) -> tuple[str, str, str]:
    root = ET.parse(path).getroot()
    floor_key = root.attrib.get("data-floor", "").strip()
    rooms = [
        element for element in root.iter() if "fp-room" in element.attrib.get("class", "").split()
    ]
    if not floor_key:
        raise ValueError("The kitchen floorplan has no data-floor key.")
    if len(rooms) != 1:
        raise ValueError("The kitchen floorplan must contain exactly one room.")

    code = rooms[0].attrib.get("data-room", "").strip()
    name = rooms[0].attrib.get("data-name", "").strip()
    if not code or len(code) > 30 or not name or len(name) > 100:
        raise ValueError("The kitchen floorplan has an invalid room code or name.")
    return floor_key, code, name


def _ensure_kitchen_floor(cursor, floor_key: str) -> int:
    cursor.execute(
        """SELECT f.floor_id, s.code
           FROM dbo.floors f
           JOIN dbo.sections s ON s.section_id = f.section_id
           WHERE f.svg_key = ?""",
        floor_key,
    )
    floors = cursor.fetchall()
    if len(floors) > 1:
        raise ValueError(f"Multiple dbo.floors rows match svg_key {floor_key!r}.")
    if floors:
        floor_id, section_code = floors[0]
        if section_code.casefold() != "kitchen":
            raise ValueError(
                f"Floor {floor_key!r} already belongs to section {section_code!r}, not 'kitchen'."
            )
        return floor_id

    cursor.execute("SELECT section_id FROM dbo.sections WHERE code = ?", "kitchen")
    sections = cursor.fetchall()
    if len(sections) > 1:
        raise ValueError("Multiple dbo.sections rows match code 'kitchen'.")
    if sections:
        section_id = sections[0][0]
    else:
        cursor.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM dbo.sections")
        section_sort_order = cursor.fetchone()[0]
        cursor.execute(
            """INSERT INTO dbo.sections (code, name, sort_order)
               OUTPUT INSERTED.section_id
               VALUES (?, ?, ?)""",
            "kitchen",
            "Kitchen",
            section_sort_order,
        )
        section_id = cursor.fetchone()[0]

    cursor.execute(
        "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM dbo.floors WHERE section_id = ?",
        section_id,
    )
    floor_sort_order = cursor.fetchone()[0]
    cursor.execute(
        """INSERT INTO dbo.floors
               (section_id, level_code, level_name, svg_key, sort_order)
           OUTPUT INSERTED.floor_id
           VALUES (?, ?, ?, ?, ?)""",
        section_id,
        "main",
        "Main area",
        floor_key,
        floor_sort_order,
    )
    return cursor.fetchone()[0]


def add_kitchen_room() -> bool:
    floor_key, code, name = read_kitchen_room()
    with transaction() as cursor:
        floor_id = _ensure_kitchen_floor(cursor, floor_key)

        cursor.execute("SELECT location_type_id FROM dbo.location_types WHERE code = 'ROOM'")
        room_types = cursor.fetchall()
        if len(room_types) != 1:
            raise ValueError(
                "Expected exactly one dbo.location_types row with code 'ROOM'; "
                f"found {len(room_types)}."
            )
        room_type_id = room_types[0][0]

        cursor.execute(
            """SELECT code, floor_id, location_type_id, is_active
               FROM dbo.locations WHERE LOWER(code) = LOWER(?)""",
            code,
        )
        existing = cursor.fetchall()
        if existing:
            if len(existing) != 1:
                raise ValueError(f"Multiple dbo.locations rows match room code {code!r}.")
            existing_code, existing_floor_id, existing_type_id, is_active = existing[0]
            if existing_code != code:
                raise ValueError(
                    f"Room code {code!r} already exists with different capitalization."
                )
            if existing_floor_id != floor_id or existing_type_id != room_type_id:
                raise ValueError(
                    f"Room {code!r} already exists with a different floor or location type."
                )
            if not is_active:
                raise ValueError(f"Room {code!r} already exists but is inactive.")
            return False

        cursor.execute(
            """INSERT INTO dbo.locations (floor_id, location_type_id, code, name)
               VALUES (?, ?, ?, ?)""",
            floor_id,
            room_type_id,
            code,
            name,
        )
    return True


def main() -> int:
    try:
        created = add_kitchen_room()
    except (OSError, ET.ParseError, ValueError, *DB_ERROR_TYPES) as exc:
        print(f"Could not add kitchen room: {exc}", file=sys.stderr)
        return 1
    finally:
        close_pool()

    print("Kitchen room added." if created else "Kitchen room already exists.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
