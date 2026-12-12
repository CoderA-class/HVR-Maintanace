import base64
import csv
import io
import os
import re
import time
import unittest
import zlib
from unittest.mock import MagicMock, patch


class RoomInventoryAndExportTests(unittest.TestCase):
    def test_export_date_range_rejects_non_whitelisted_sql_identifiers(self):
        from app.routes.exports import _range

        with self.assertRaisesRegex(ValueError, "Unsupported date-range column"):
            _range("users.password_hash")

    def setUp(self):
        self.environment = patch.dict(
            os.environ,
            {
                "FLASK_SECRET_KEY": "a-very-strong-test-secret-key-for-unit-tests",
                "DATABASE_BACKEND": "supabase",
                "SUPABASE_DB_URL": "postgresql://user:pw@pooler.example:6543/postgres",
            },
        )
        self.environment.start()
        from app import create_app

        self.app = create_app()
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session.update(
                user_id=1,
                username="admin",
                role="ADMIN",
                _session_version=1,
                _checked_at=time.time(),
                _csrf="test-token",
            )

    def tearDown(self):
        self.environment.stop()

    def test_reports_page_preserves_active_filters_in_export_form(self):
        with patch(
            "app.routes.exports.query_all",
            side_effect=[[{"total": 0}], [], [{"code": "101", "name": "Room 101"}]],
        ):
            response = self.client.get(
                "/reports?from=2026-01-01&to=2026-01-31&room=101&type=CONDITION&status=SUBMITTED"
            )

        self.assertEqual(response.status_code, 200)
        markup = response.get_data(as_text=True)
        self.assertIn('action="/reports/export/csv"', markup)
        self.assertIn('name="from" value="2026-01-01"', markup)
        self.assertIn('name="to" value="2026-01-31"', markup)
        self.assertIn('name="room" value="101"', markup)
        self.assertIn('name="type" value="CONDITION"', markup)
        self.assertIn('name="status" value="SUBMITTED"', markup)

    def test_reports_page_renders_server_pagination_links(self):
        record = {
            "record_id": 51,
            "submitted_at": None,
            "record_type": "CONDITION",
            "person": "Inspector",
            "summary": "Completed",
            "status": "Submitted",
            "room": "101",
            "submitted_by": "tester",
        }
        with patch(
            "app.routes.exports.query_all",
            side_effect=[[{"total": 51}], [record], []],
        ):
            response = self.client.get("/reports?page=2")

        self.assertEqual(response.status_code, 200)
        markup = response.get_data(as_text=True)
        self.assertIn("Page 2 of 2", markup)
        self.assertIn('page=1', markup)

    def test_report_csv_export_applies_selected_filters(self):
        from datetime import date

        from app.periods import local_midnight_utc

        report_row = {
            "record_id": 9,
            "submitted_at": local_midnight_utc(date(2026, 1, 15)),
            "record_type": "CONDITION",
            "person": "Test Inspector",
            "summary": "Completed",
            "status": "Submitted",
            "room": "101",
            "submitted_by": "tester",
        }
        with (
            patch(
                "app.routes.exports.query_all",
                side_effect=[[{"total": 1}], [report_row]],
            ) as query,
            patch("app.routes.exports.audit"),
        ):
            response = self.client.get(
                "/reports/export/csv?from=2026-01-01&to=2026-01-31&room=101&type=CONDITION&status=SUBMITTED"
            )

        self.assertEqual(response.status_code, 200)
        sql, params = query.call_args.args
        self.assertIn("c.submitted_at >= ?", sql)
        self.assertIn("c.submitted_at < ?", sql)
        self.assertIn("l.code = ?", sql)
        self.assertIn("c.check_type = ?", sql)
        self.assertEqual(
            params[:4],
            (
                local_midnight_utc(date(2026, 1, 1)),
                local_midnight_utc(date(2026, 2, 1)),
                "101",
                "CONDITION",
            ),
        )
        self.assertEqual(params[-2:], (0, 500))
        self.assertIn(b"Test Inspector", response.data)

    def test_report_csv_export_fetches_records_in_bounded_pages(self):
        rows = [
            {
                "record_id": record_id,
                "submitted_at": None,
                "record_type": "CONDITION",
                "person": "Inspector",
                "summary": "Completed",
                "status": "Submitted",
                "room": "101",
                "submitted_by": "tester",
            }
            for record_id in range(501)
        ]

        def query(sql, params=()):
            if "COUNT(*) AS total" in sql:
                return [{"total": len(rows)}]
            self.assertIn("WHERE page_row > ? AND page_row <= ?", sql)
            return rows[params[-2] : params[-1]]

        with (
            patch("app.routes.exports.query_all", side_effect=query) as database_query,
            patch("app.routes.exports.audit"),
        ):
            response = self.client.get("/reports/export/csv?type=CONDITION", buffered=True)

        self.assertEqual(response.status_code, 200)
        records = list(csv.reader(io.StringIO(response.get_data(as_text=True).lstrip("\ufeff"))))
        self.assertEqual(len(records), 502)
        self.assertEqual(database_query.call_count, 3)
        self.assertEqual(database_query.call_args_list[1].args[1][-2:], (0, 500))
        self.assertEqual(database_query.call_args_list[2].args[1][-2:], (500, 1000))

    def test_report_xlsx_export_fetches_records_in_bounded_pages(self):
        from openpyxl import load_workbook

        rows = [
            {
                "record_id": record_id,
                "submitted_at": None,
                "record_type": "CONDITION",
                "person": "Inspector",
                "summary": "Completed",
                "status": "Submitted",
                "room": "101",
                "submitted_by": "tester",
            }
            for record_id in range(501)
        ]

        def query(sql, params=()):
            if "COUNT(*) AS total" in sql:
                return [{"total": len(rows)}]
            self.assertIn("WHERE page_row > ? AND page_row <= ?", sql)
            return rows[params[-2] : params[-1]]

        with (
            patch("app.routes.exports.query_all", side_effect=query) as database_query,
            patch("app.routes.exports.audit"),
        ):
            response = self.client.get("/reports/export/xlsx?type=CONDITION", buffered=True)
            workbook = load_workbook(io.BytesIO(response.get_data()), read_only=True)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(sum(1 for _ in workbook.active.iter_rows()), 502)
        self.assertEqual(database_query.call_count, 3)
        self.assertEqual(database_query.call_args_list[1].args[1][-2:], (0, 500))
        self.assertEqual(database_query.call_args_list[2].args[1][-2:], (500, 1000))
        workbook.close()

    @staticmethod
    def _room_export_row():
        return {
            "code": "A-12",
            "name": "Science room",
            "occupant_name": "Ms. Smith\nMr. Jones",
            "section_name": "Floors",
            "level_name": "Ground floor",
            "status": "OK",
            "last_check_at": None,
            "open_tickets": 0,
            "notes": None,
            "item": "Projector",
            "item_description": "Ceiling mounted",
            "expected": 1,
            "actual": 1,
            "difference": 0,
        }

    def test_room_export_contains_room_details_and_inventory(self):
        with (
            patch("app.routes.exports.query_all", return_value=[self._room_export_row()]) as query,
            patch("app.routes.exports.audit"),
        ):
            response = self.client.get("/export/room/A-12/csv")

        self.assertEqual(response.status_code, 200)
        self.assertIn('filename="hvr-room-A-12-', response.headers["Content-Disposition"])
        records = list(csv.reader(io.StringIO(response.get_data().decode("utf-8-sig"))))
        self.assertEqual(records[0][0:4], ["Room", "Room name", "Assigned people", "Section"])
        self.assertEqual(
            records[0][-5:],
            [
                "Inventory item",
                "Item description",
                "Expected quantity",
                "Last counted quantity",
                "Difference",
            ],
        )
        self.assertEqual(records[1][0:3], ["A-12", "Science room", "Ms. Smith\nMr. Jones"])
        self.assertEqual(records[1][-5:], ["Projector", "Ceiling mounted", "1", "1", "0"])
        self.assertIn("WHERE l.is_active = 1  AND l.code = ?", query.call_args.args[0])
        self.assertEqual(query.call_args.args[1], ("A-12",))

    def test_all_rooms_export_includes_inventory_columns(self):
        with (
            patch("app.routes.exports.query_all", return_value=[self._room_export_row()]),
            patch("app.routes.exports.audit"),
        ):
            response = self.client.get("/export/rooms/csv")

        self.assertEqual(response.status_code, 200)
        records = list(csv.reader(io.StringIO(response.get_data().decode("utf-8-sig"))))
        self.assertIn("Inventory item", records[0])
        self.assertEqual(records[1][0], "A-12")

    def test_room_export_returns_not_found_for_unknown_room(self):
        with patch("app.routes.exports.query_all", return_value=[]):
            response = self.client.get("/export/room/MISSING/csv")

        self.assertEqual(response.status_code, 404)

    def test_room_pdf_export_contains_room_details_and_inventory(self):
        with (
            patch("app.routes.exports.query_all", return_value=[self._room_export_row()]),
            patch("app.routes.exports.audit"),
        ):
            response = self.client.get("/export/room/A-12/pdf")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/pdf")
        self.assertIn('filename="hvr-room-A-12-', response.headers["Content-Disposition"])
        self.assertTrue(response.data.startswith(b"%PDF-"))
        pdf_stream = re.search(rb"stream\r?\n(.*?)~>endstream", response.data, re.DOTALL).group(1)
        pdf_text = zlib.decompress(
            base64.a85decode(re.sub(rb"\s+", b"", pdf_stream).removesuffix(b"~>"))
        )
        self.assertIn(b"Science room", pdf_text)
        self.assertIn(b"Projector", pdf_text)

    def test_all_rooms_pdf_export_is_available(self):
        with (
            patch("app.routes.exports.query_all", return_value=[self._room_export_row()]),
            patch("app.routes.exports.audit"),
        ):
            response = self.client.get("/export/rooms/pdf")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/pdf")
        self.assertIn('filename="hvr-rooms-', response.headers["Content-Disposition"])
        self.assertTrue(response.data.startswith(b"%PDF-"))

    def test_non_admin_cannot_export_room(self):
        with self.client.session_transaction() as session:
            session["role"] = "STAFF"

        response = self.client.get("/export/room/A-12/csv")

        self.assertEqual(response.status_code, 403)

    def test_room_editor_saves_quantity_and_explicit_removal(self):
        room = {
            "location_id": 12,
            "code": "A-12",
            "name": "Science room",
            "occupant_name": "Ms. Smith",
            "section_name": "Floors",
            "level_name": "Ground floor",
        }
        inventory = [
            {"id": 4, "name": "Projector", "description": None, "expected": 1},
            {"id": 5, "name": "Desk", "description": None, "expected": 20},
        ]
        cursor = MagicMock()
        with (
            patch("app.routes.admin.query_one", return_value=room),
            patch("app.routes.admin.query_all", side_effect=[inventory, []]),
            patch("app.routes.admin.transaction") as transaction,
            patch("app.routes.admin.audit"),
        ):
            transaction.return_value.__enter__.return_value = cursor
            response = self.client.post(
                "/admin/rooms/A-12",
                data={
                    "_csrf": "test-token",
                    "action": "save_inventory",
                    "inventory_qty_4": "0",
                    "inventory_qty_5": "20",
                    "remove_inventory_5": "1",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("#inventory"))
        self.assertEqual(cursor.execute.call_count, 2)
        self.assertEqual(cursor.execute.call_args_list[0].args[1:], (0, 12, 4))
        self.assertEqual(cursor.execute.call_args_list[1].args[1:], (12, 5))
        self.assertIn("UPDATE dbo.location_inventory", cursor.execute.call_args_list[0].args[0])
        self.assertIn(
            "DELETE FROM dbo.location_inventory", cursor.execute.call_args_list[1].args[0]
        )

    def test_room_editor_saves_multiple_assigned_people(self):
        room = {
            "location_id": 12,
            "code": "A-12",
            "name": "Science room",
            "occupant_name": "Ms. Smith",
            "section_name": "Floors",
            "level_name": "Ground floor",
        }
        cursor = MagicMock()
        with (
            patch("app.routes.admin.query_one", return_value=room),
            patch("app.routes.admin.query_all", side_effect=[[], []]),
            patch("app.routes.admin.transaction") as transaction,
            patch("app.routes.admin.audit"),
        ):
            transaction.return_value.__enter__.return_value = cursor
            response = self.client.post(
                "/admin/rooms/A-12",
                data={
                    "_csrf": "test-token",
                    "action": "save_room",
                    "name": "Science room",
                    "occupant_name": "  Ms. Smith  \n\n  Mr. Jones  ",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertIn(
            "UPDATE dbo.locations SET name = ?, occupant_name = ?", cursor.execute.call_args.args[0]
        )
        self.assertEqual(
            cursor.execute.call_args.args[1:], ("Science room", "Ms. Smith\nMr. Jones", 12)
        )

    def test_room_editor_displays_multiple_assigned_people(self):
        room = {
            "location_id": 12,
            "code": "A-12",
            "name": "Science room",
            "occupant_name": "Ms. Smith\nMr. Jones",
            "section_name": "Floors",
            "level_name": "Ground floor",
        }
        with (
            patch("app.routes.admin.query_one", return_value=room),
            patch("app.routes.admin.query_all", side_effect=[[], []]),
        ):
            response = self.client.get("/admin/rooms/A-12")

        self.assertEqual(response.status_code, 200)
        markup = response.get_data(as_text=True)
        self.assertIn('name="occupant_name" maxlength="500"', markup)
        self.assertIn("Ms. Smith\nMr. Jones</textarea>", markup)

    def test_room_editor_rejects_assigned_people_over_limit(self):
        room = {
            "location_id": 12,
            "code": "A-12",
            "name": "Science room",
            "occupant_name": None,
            "section_name": "Floors",
            "level_name": "Ground floor",
        }
        with (
            patch("app.routes.admin.query_one", return_value=room),
            patch("app.routes.admin.query_all", side_effect=[[], []]),
            patch("app.routes.admin.transaction") as transaction,
        ):
            response = self.client.post(
                "/admin/rooms/A-12",
                data={
                    "_csrf": "test-token",
                    "action": "save_room",
                    "name": "Science room",
                    "occupant_name": "x" * 501,
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("500 characters or fewer", response.get_data(as_text=True))
        transaction.assert_not_called()

    def test_invalid_inventory_keeps_values_and_does_not_save(self):
        room = {
            "location_id": 12,
            "code": "A-12",
            "name": "Science room",
            "occupant_name": None,
            "section_name": "Floors",
            "level_name": "Ground floor",
        }
        inventory = [
            {"id": 4, "name": "Projector", "description": None, "expected": 1},
            {"id": 5, "name": "Desk", "description": None, "expected": 20},
        ]
        with (
            patch("app.routes.admin.query_one", return_value=room),
            patch("app.routes.admin.query_all", side_effect=[inventory, []]),
            patch("app.routes.admin.transaction") as transaction,
        ):
            response = self.client.post(
                "/admin/rooms/A-12",
                data={
                    "_csrf": "test-token",
                    "action": "save_inventory",
                    "inventory_qty_4": "-1",
                    "inventory_qty_5": "20",
                    "remove_inventory_5": "1",
                },
            )

        self.assertEqual(response.status_code, 200)
        markup = response.get_data(as_text=True)
        self.assertIn(
            'name="inventory_qty_4" type="number" inputmode="numeric" min="0" max="99999" step="1" aria-label="Expected quantity for Projector" value="-1"',
            markup,
        )
        self.assertIn('name="remove_inventory_5" value="1" checked', markup)
        transaction.assert_not_called()

    def test_non_ascii_quantity_is_rejected_without_saving(self):
        room = {
            "location_id": 12,
            "code": "A-12",
            "name": "Science room",
            "occupant_name": None,
            "section_name": "Floors",
            "level_name": "Ground floor",
        }
        inventory = [{"id": 4, "name": "Projector", "description": None, "expected": 1}]
        with (
            patch("app.routes.admin.query_one", return_value=room),
            patch("app.routes.admin.query_all", side_effect=[inventory, []]),
            patch("app.routes.admin.transaction") as transaction,
        ):
            response = self.client.post(
                "/admin/rooms/A-12",
                data={
                    "_csrf": "test-token",
                    "action": "save_inventory",
                    "inventory_qty_4": "²",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn('value="²"', response.get_data(as_text=True))
        transaction.assert_not_called()

    def test_room_editor_exposes_inventory_and_room_exports(self):
        room = {
            "location_id": 12,
            "code": "A-12",
            "name": "Science room",
            "occupant_name": None,
            "section_name": "Floors",
            "level_name": "Ground floor",
        }
        with (
            patch("app.routes.admin.query_one", return_value=room),
            patch(
                "app.routes.admin.query_all",
                side_effect=[
                    [{"id": 4, "name": "Projector", "description": "Portable", "expected": 1}],
                    [],
                ],
            ),
        ):
            response = self.client.get("/admin/rooms/A-12")

        self.assertEqual(response.status_code, 200)
        markup = response.get_data(as_text=True)
        self.assertIn('aria-label="Download room A-12"', markup)
        self.assertIn('href="/export/room/A-12/csv"', markup)
        self.assertIn('href="/export/room/A-12/pdf"', markup)
        self.assertNotIn("/export/room/A-12/xlsx", markup)
        self.assertIn("Save inventory", markup)
        self.assertIn("Select Remove to stop tracking it in this room.", markup)
        self.assertIn('data-dialog-open="room-add-modal"', markup)
        self.assertIn('<dialog id="room-add-modal" class="modal room-add-modal"', markup)
        self.assertIn("data-app-dialog", markup)
        self.assertIn('name="item_name"', markup)
        self.assertNotIn('class="room-add-details"', markup)

    def test_manage_rooms_exposes_all_room_and_per_room_exports(self):
        room = {
            "code": "A-12",
            "name": "Science room",
            "occupant_name": None,
            "section_name": "Floors",
            "level_name": "Ground floor",
        }
        with patch("app.routes.admin._admin_floorplans", return_value=([], [], [room])):
            response = self.client.get("/admin/floorplans")

        self.assertEqual(response.status_code, 200)
        markup = response.get_data(as_text=True)
        self.assertIn('href="/export/rooms/csv"', markup)
        self.assertIn('href="/export/rooms/pdf"', markup)
        self.assertIn('href="/export/room/A-12/csv"', markup)
        self.assertIn('href="/export/room/A-12/pdf"', markup)
        self.assertEqual(markup.count('room-download-trigger"'), 2)
        self.assertNotIn("/export/room/A-12/xlsx", markup)


if __name__ == "__main__":
    unittest.main()
