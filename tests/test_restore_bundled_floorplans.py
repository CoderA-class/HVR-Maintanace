import unittest
from contextlib import nullcontext
from unittest.mock import patch

from scripts.restore_bundled_floorplans import (
    FLOORPLANS,
    _seed_floor_rows,
    _validate_bundled_floorplans,
)


class _EmptyDatabaseCursor:
    def __init__(self):
        self.results = []
        self.section_id = 0
        self.floor_id = 0
        self.sections = []
        self.floors = []
        self.executed = []

    def execute(self, sql, *parameters):
        self.executed.append((sql, parameters))
        statement = " ".join(sql.split()).upper()
        if statement.startswith("SELECT LOCATION_TYPE_ID"):
            self.results = [(1,)]
        elif statement.startswith("SELECT SECTION_ID, CODE, NAME, SORT_ORDER"):
            self.results = list(self.sections)
        elif statement.startswith("SELECT F.FLOOR_ID, F.SECTION_ID"):
            self.results = list(self.floors)
        elif statement.startswith("INSERT INTO DBO.SECTIONS"):
            self.section_id += 1
            code, name, sort_order = parameters
            self.sections.append((self.section_id, code, name, sort_order))
            self.results = [(self.section_id,)]
        elif statement.startswith("INSERT INTO DBO.FLOORS"):
            self.floor_id += 1
            section_id, level_code, _level_name, svg_key, _sort_order = parameters
            section_code = next(row[1] for row in self.sections if row[0] == section_id)
            self.floors.append(
                (self.floor_id, section_id, level_code, svg_key, section_code)
            )
            self.results = [(self.floor_id,)]
        else:
            raise AssertionError(f"Unexpected SQL: {sql}")
        return self

    def fetchall(self):
        return list(self.results)

    def fetchone(self):
        return self.results[0] if self.results else None


class RestoreBundledFloorplansTests(unittest.TestCase):
    def test_bundled_svgs_match_the_floor_mapping_and_have_rooms(self):
        floorplans = _validate_bundled_floorplans()

        self.assertEqual(set(floorplans), {floorplan[0] for floorplan in FLOORPLANS})
        self.assertTrue(all(rooms for rooms in floorplans.values()))
        self.assertEqual(
            len([code for rooms in floorplans.values() for code in rooms]),
            len({code for rooms in floorplans.values() for code in rooms}),
        )

    def test_seeds_two_sections_and_four_floors(self):
        cursor = _EmptyDatabaseCursor()
        with patch(
            "scripts.restore_bundled_floorplans.transaction", return_value=nullcontext(cursor)
        ):
            sections_created, floors_created = _seed_floor_rows()
            second_sections_created, second_floors_created = _seed_floor_rows()

        self.assertEqual((sections_created, floors_created), (2, 4))
        self.assertEqual((second_sections_created, second_floors_created), (0, 0))
        inserts = [sql for sql, _parameters in cursor.executed]
        self.assertEqual(sum("INSERT INTO dbo.sections" in sql for sql in inserts), 2)
        self.assertEqual(sum("INSERT INTO dbo.floors" in sql for sql in inserts), 4)

    def test_dry_run_counts_without_inserting_rows(self):
        cursor = _EmptyDatabaseCursor()
        with patch(
            "scripts.restore_bundled_floorplans.transaction", return_value=nullcontext(cursor)
        ):
            sections_created, floors_created = _seed_floor_rows(dry_run=True)

        self.assertEqual((sections_created, floors_created), (2, 4))
        self.assertFalse(any("INSERT INTO" in sql for sql, _parameters in cursor.executed))


if __name__ == "__main__":
    unittest.main()