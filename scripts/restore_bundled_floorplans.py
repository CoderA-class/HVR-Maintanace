"""Restore floors and rooms from the bundled SVG floorplans.

Run from the project root:

    python -m scripts.restore_bundled_floorplans --dry-run
    python -m scripts.restore_bundled_floorplans
"""

import argparse
import sys

from app.db import DB_ERROR_TYPES, close_pool, transaction
from scripts.add_kitchen_room import add_kitchen_room
from scripts.sync_locations import DEFAULT_FLOORPLAN_DIR, read_floorplans, sync_locations

FLOORPLANS = (
    ("dogters_bottom", "dogters", "Dogters", "bottom", "Onderste Vloer", 1),
    ("dogters_top", "dogters", "Dogters", "top", "Boonste Vloer", 2),
    ("seuns_bottom", "seuns", "Seuns", "bottom", "Onderste Vloer", 1),
    ("seuns_top", "seuns", "Seuns", "top", "Boonste Vloer", 2),
)
SECTIONS = (("dogters", "Dogters"), ("seuns", "Seuns"))


def _validate_bundled_floorplans() -> dict[str, dict[str, str]]:
    floorplans = read_floorplans(DEFAULT_FLOORPLAN_DIR)
    expected = {floorplan[0] for floorplan in FLOORPLANS}
    if set(floorplans) != expected:
        missing = sorted(expected - set(floorplans))
        unexpected = sorted(set(floorplans) - expected)
        details = []
        if missing:
            details.append(f"missing SVGs: {', '.join(missing)}")
        if unexpected:
            details.append(f"unexpected SVGs: {', '.join(unexpected)}")
        raise ValueError(
            "Bundled floorplans do not match the restore map ("
            + "; ".join(details)
            + ")."
        )
    return floorplans


def _seed_floor_rows(dry_run: bool = False) -> tuple[int, int]:
    section_count = 0
    floor_count = 0
    with transaction() as cursor:
        cursor.execute("SELECT location_type_id FROM dbo.location_types WHERE code = 'ROOM'")
        room_types = cursor.fetchall()
        if len(room_types) != 1:
            raise ValueError(
                "Expected exactly one dbo.location_types row with code 'ROOM'; "
                f"found {len(room_types)}."
            )

        cursor.execute("SELECT section_id, code, name, sort_order FROM dbo.sections")
        sections = list(cursor.fetchall())
        section_ids = {}
        next_section_order = max((row[3] for row in sections), default=0) + 1
        for code, name in SECTIONS:
            matches = [row for row in sections if row[1].casefold() == code]
            if len(matches) > 1:
                raise ValueError(f"Multiple dbo.sections rows match code {code!r}.")
            if matches:
                section_ids[code] = matches[0][0]
                continue

            section_count += 1
            if dry_run:
                section_ids[code] = None
                continue

            cursor.execute(
                """INSERT INTO dbo.sections (code, name, sort_order)
                   OUTPUT INSERTED.section_id
                   VALUES (?, ?, ?)""",
                code,
                name,
                next_section_order,
            )
            section_id = cursor.fetchone()[0]
            sections.append((section_id, code, name, next_section_order))
            section_ids[code] = section_id
            next_section_order += 1

        cursor.execute(
            """SELECT f.floor_id, f.section_id, f.level_code, f.svg_key, s.code
               FROM dbo.floors f
               JOIN dbo.sections s ON s.section_id = f.section_id"""
        )
        floors = list(cursor.fetchall())
        for svg_key, section_code, _section_name, level_code, level_name, sort_order in FLOORPLANS:
            matches = [
                row
                for row in floors
                if row[3] == svg_key
                or (row[4].casefold() == section_code and row[2] == level_code)
            ]
            if len(matches) > 1:
                raise ValueError(f"Multiple dbo.floors rows match floorplan {svg_key!r}.")
            if matches:
                floor = matches[0]
                if (
                    floor[3] != svg_key
                    or floor[2] != level_code
                    or floor[4].casefold() != section_code
                ):
                    raise ValueError(
                        f"Floorplan {svg_key!r} conflicts with an existing dbo.floors row."
                    )
                continue

            floor_count += 1
            if dry_run:
                continue

            cursor.execute(
                """INSERT INTO dbo.floors
                       (section_id, level_code, level_name, svg_key, sort_order)
                   OUTPUT INSERTED.floor_id
                   VALUES (?, ?, ?, ?, ?)""",
                section_ids[section_code],
                level_code,
                level_name,
                svg_key,
                sort_order,
            )
            floor_id = cursor.fetchone()[0]
            floors.append(
                (floor_id, section_ids[section_code], level_code, svg_key, section_code)
            )

    return section_count, floor_count


def restore_bundled_floorplans(dry_run: bool = False) -> dict[str, int]:
    floorplans = _validate_bundled_floorplans()
    sections_created, floors_created = _seed_floor_rows(dry_run)
    room_codes = sum(len(rooms) for rooms in floorplans.values())
    if dry_run:
        return {
            "sections_created": sections_created,
            "floors_created": floors_created,
            "room_codes": room_codes,
            "rooms_created": 0,
            "rooms_repaired": 0,
            "rooms_unchanged": 0,
            "kitchen_created": 0,
        }

    rooms_created, rooms_repaired, rooms_unchanged = sync_locations(DEFAULT_FLOORPLAN_DIR)
    kitchen_created = int(add_kitchen_room())
    return {
        "sections_created": sections_created,
        "floors_created": floors_created,
        "room_codes": room_codes,
        "rooms_created": rooms_created,
        "rooms_repaired": rooms_repaired,
        "rooms_unchanged": rooms_unchanged,
        "kitchen_created": kitchen_created,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate the floorplans and count missing section/floor rows without writing",
    )
    args = parser.parse_args()
    try:
        result = restore_bundled_floorplans(dry_run=args.dry_run)
    except (OSError, UnicodeError, ValueError, *DB_ERROR_TYPES) as exc:
        print(f"Floorplan restore failed: {exc}", file=sys.stderr)
        return 1
    finally:
        close_pool()

    if args.dry_run:
        print(
            f"Dry run: would create {result['sections_created']} section(s) and "
            f"{result['floors_created']} floor(s); bundled SVGs contain "
            f"{result['room_codes']} room code(s). No changes were made."
        )
    else:
        print(
            f"Created {result['sections_created']} section(s) and "
            f"{result['floors_created']} floor(s); room sync created "
            f"{result['rooms_created']}, repaired {result['rooms_repaired']}, "
            f"and left {result['rooms_unchanged']} unchanged; "
            f"kitchen room {'created' if result['kitchen_created'] else 'already existed'}."
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())