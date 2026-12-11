"""Synchronize dbo.locations with the rooms drawn in the floorplan SVGs.

Run from the project root:

    python -m scripts.sync_locations
    python -m scripts.sync_locations --dry-run

The script creates missing rooms, imports their optional data-name labels, and
corrects floor/type if needed. It does not delete locations or alter existing
checks, inventory, or tickets.
"""

import argparse
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

from app.db import DB_ERROR_TYPES, query_all, transaction

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FLOORPLAN_DIR = PROJECT_ROOT / "public" / "static" / "floorplans"


def read_floorplans(folder: Path) -> dict[str, dict[str, str]]:
    if not folder.is_dir():
        raise ValueError(f"Floorplan directory does not exist: {folder}")

    floorplans: dict[str, dict[str, str]] = {}
    codes_to_files: dict[str, list[str]] = defaultdict(list)
    for path in sorted(folder.glob("*.svg")):
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError as exc:
            raise ValueError(f"Could not parse floorplan {path.name}: {exc}") from exc

        rooms = {}
        for element in root.iter():
            code = element.attrib.get("data-room", "").strip()
            if not code:
                continue
            name = element.attrib.get("data-name", "").strip()
            if code in rooms:
                raise ValueError(f"Room code {code!r} occurs more than once in {path.name}")
            if len(code) > 30 or len(name) > 100:
                raise ValueError(f"A room code or name in {path.name} exceeds its limit")
            rooms[code] = name
        if not rooms:
            raise ValueError(f"No data-room identifiers found in {path.name}")

        floorplans[path.stem] = rooms
        for code in rooms:
            codes_to_files[code].append(path.name)

    for code, files in codes_to_files.items():
        if len(files) <= 1:
            continue
        raise ValueError(f"Room code {code!r} occurs on multiple floorplans: {', '.join(files)}")
    if not floorplans:
        raise ValueError(f"No SVG floorplans found in {folder}")
    return floorplans


def sync_locations(folder: Path, dry_run: bool = False) -> tuple[int, int, int]:
    floorplans = read_floorplans(folder)
    floors = query_all(
        """
        SELECT f.floor_id, f.svg_key
        FROM dbo.floors f
        JOIN dbo.sections s ON s.section_id = f.section_id
        ORDER BY s.sort_order, f.sort_order
        """
    )
    floor_by_svg = {row["svg_key"]: row["floor_id"] for row in floors}
    if len(floor_by_svg) != len(floors):
        raise ValueError("Database contains duplicate floor svg_key values")

    missing_files = sorted(set(floor_by_svg) - set(floorplans))
    missing_floors = sorted(set(floorplans) - set(floor_by_svg))
    if missing_files or missing_floors:
        problems = []
        if missing_files:
            problems.append(f"missing floorplan SVG(s): {', '.join(missing_files)}")
        if missing_floors:
            problems.append(f"no matching dbo.floors row(s): {', '.join(missing_floors)}")
        raise ValueError("; ".join(problems))

    expected = {}
    for svg_key, rooms in floorplans.items():
        for code, name in rooms.items():
            expected[code] = (floor_by_svg[svg_key], name)
    room_types = query_all("SELECT location_type_id FROM dbo.location_types WHERE code = 'ROOM'")
    if len(room_types) != 1:
        raise ValueError(
            f"Expected exactly one dbo.location_types row with code 'ROOM'; found {len(room_types)}"
        )
    room_type_id = room_types[0]["location_type_id"]

    created = repaired = unchanged = 0
    with transaction() as cursor:
        cursor.execute(
            "SELECT location_id, floor_id, location_type_id, code, name, is_active "
            "FROM dbo.locations"
        )
        columns = [
            column.name if hasattr(column, "name") else column[0] for column in cursor.description
        ]
        existing_rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
        existing = {}
        for row in existing_rows:
            code = row["code"].strip()
            if code in expected:
                if code in existing:
                    raise ValueError(f"Multiple dbo.locations rows use room code {code!r}")
                existing[code] = row

        for code, (floor_id, name) in sorted(expected.items()):
            row = existing.get(code)
            if row is None:
                created += 1
                if not dry_run:
                    cursor.execute(
                        """
                        INSERT INTO dbo.locations
                            (floor_id, location_type_id, code, name)
                        VALUES (?, ?, ?, ?)
                        """,
                        floor_id,
                        room_type_id,
                        code,
                        name or f"Room {code}",
                    )
                continue

            needs_repair = (
                row["floor_id"] != floor_id
                or row["location_type_id"] != room_type_id
                or not row["is_active"]
                or not row["name"]
                or bool(name and row["name"] == f"Room {code}")
            )
            if not needs_repair:
                unchanged += 1
                continue

            repaired += 1
            if not dry_run:
                cursor.execute(
                    """
                    UPDATE dbo.locations
                    SET floor_id = ?, location_type_id = ?, is_active = 1,
                        name = CASE WHEN name IS NULL OR LTRIM(RTRIM(name)) = ''
                                         OR name = ?
                                    THEN ? ELSE name END
                    WHERE location_id = ?
                    """,
                    floor_id,
                    room_type_id,
                    f"Room {code}",
                    name or f"Room {code}",
                    row["location_id"],
                )

    return created, repaired, unchanged


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--floorplans",
        type=Path,
        default=DEFAULT_FLOORPLAN_DIR,
        help="directory containing the floorplan SVG files",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate and count changes without writing to the database",
    )
    args = parser.parse_args()

    try:
        created, repaired, unchanged = sync_locations(args.floorplans, args.dry_run)
    except (OSError, UnicodeError, ValueError, *DB_ERROR_TYPES) as exc:
        print(f"Room synchronization failed: {exc}", file=sys.stderr)
        return 1

    prefix = "Would create" if args.dry_run else "Created"
    print(
        f"{prefix} {created} room(s); "
        f"{'would repair' if args.dry_run else 'repaired'} {repaired}; "
        f"already correct: {unchanged}."
    )
    if args.dry_run:
        print("Dry run only; no database changes were made.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
