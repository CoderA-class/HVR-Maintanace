import unittest
from unittest.mock import Mock, patch

from scripts.add_kitchen_room import add_kitchen_room, read_kitchen_room


class AddKitchenRoomTests(unittest.TestCase):
    def test_reads_room_metadata_from_kitchen_floorplan(self):
        self.assertEqual(read_kitchen_room(), ("kitchen", "KITCHEN", "Kitchen"))

    @patch(
        "scripts.add_kitchen_room.read_kitchen_room", return_value=("kitchen", "KITCHEN", "Kitchen")
    )
    @patch("scripts.add_kitchen_room.transaction")
    def test_inserts_kitchen_when_floor_and_room_type_exist(self, transaction, _read_room):
        cursor = Mock()
        cursor.fetchall.side_effect = [[(12, "kitchen")], [(1,)], []]
        transaction.return_value.__enter__.return_value = cursor

        self.assertTrue(add_kitchen_room())

        self.assertEqual(cursor.execute.call_count, 4)
        insert_sql, *insert_params = cursor.execute.call_args.args
        self.assertIn("INSERT INTO dbo.locations", insert_sql)
        self.assertEqual(insert_params, [12, 1, "KITCHEN", "Kitchen"])

    @patch(
        "scripts.add_kitchen_room.read_kitchen_room", return_value=("kitchen", "KITCHEN", "Kitchen")
    )
    @patch("scripts.add_kitchen_room.transaction")
    def test_does_not_duplicate_an_existing_active_kitchen(self, transaction, _read_room):
        cursor = Mock()
        cursor.fetchall.side_effect = [[(12, "kitchen")], [(1,)], [("KITCHEN", 12, 1, True)]]
        transaction.return_value.__enter__.return_value = cursor

        self.assertFalse(add_kitchen_room())

        self.assertEqual(cursor.execute.call_count, 3)

    @patch(
        "scripts.add_kitchen_room.read_kitchen_room", return_value=("kitchen", "KITCHEN", "Kitchen")
    )
    @patch("scripts.add_kitchen_room.transaction")
    def test_creates_kitchen_section_floor_and_room_when_missing(self, transaction, _read_room):
        cursor = Mock()
        cursor.fetchall.side_effect = [[], [], [(1,)], []]
        cursor.fetchone.side_effect = [(3,), (7,), (1,), (12,)]
        transaction.return_value.__enter__.return_value = cursor

        self.assertTrue(add_kitchen_room())

        self.assertEqual(cursor.execute.call_count, 9)
        self.assertEqual(cursor.execute.call_args_list[3].args[1:], ("kitchen", "Kitchen", 3))
        self.assertEqual(
            cursor.execute.call_args_list[5].args[1:],
            (7, "main", "Main area", "kitchen", 1),
        )
        self.assertEqual(cursor.execute.call_args_list[8].args[1:], (12, 1, "KITCHEN", "Kitchen"))


if __name__ == "__main__":
    unittest.main()
