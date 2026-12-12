import os
import time
import unittest
from pathlib import Path
from unittest.mock import patch


class AdminInventoryTests(unittest.TestCase):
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

    def test_inventory_page_renders_tabs_and_filters(self):
        with patch(
            "app.routes.inventory.query_all",
            side_effect=[
                [
                    {
                        "id": 1,
                        "name": "Projector",
                        "description": "AV",
                        "is_active": 1,
                        "rooms_used": 1,
                    }
                ],
                [
                    {
                        "id": 3,
                        "code": "101",
                        "name": "Room 101",
                        "section_name": "Dormitories",
                        "level_name": "Ground",
                    }
                ],
                [
                    {
                        "room_code": "101",
                        "room_name": "Room 101",
                        "section_name": "Dormitories",
                        "level_name": "Ground",
                        "item_id": 1,
                        "item_name": "Projector",
                        "expected": 1,
                        "actual": 0,
                    }
                ],
            ],
        ):
            response = self.client.get("/inventory")

        self.assertEqual(response.status_code, 200)
        markup = response.get_data(as_text=True)
        self.assertIn("Catalogue", markup)
        self.assertIn("By room", markup)
        self.assertIn("Overview &amp; discrepancies", markup)
        self.assertIn('class="section-heading inventory-overview-heading"', markup)
        self.assertIn('class="filter-disclosure inventory-filter-disclosure"', markup)
        self.assertIn('id="inventory-overview-filter-panel"', markup)
        self.assertIn("Export CSV", markup)
        self.assertIn("Projector", markup)
        self.assertIn("Select all rooms on this floor", markup)
        self.assertIn("Problems only", markup)
        self.assertIn('data-dialog-open="inventory-add-modal"', markup)
        self.assertIn('data-dialog-open="inventory-import-modal"', markup)
        self.assertIn('id="inventory-edit-modal"', markup)
        self.assertIn("data-inventory-edit", markup)
        self.assertIn('id="inventory-assign-modal"', markup)
        self.assertIn('id="inventory-copy-modal"', markup)
        self.assertIn("inventory-assign-location.svg", markup)
        self.assertIn("inventory-copy-room.svg", markup)
        self.assertNotIn('class="inventory-item-edit"', markup)

    def test_submitted_status_badge_has_no_clock_icon(self):
        with self.app.app_context():
            badge = self.app.jinja_env.get_template("_macros.html").module.status_badge("SUBMITTED")

        self.assertIn("Submitted", badge)
        self.assertNotIn("i-clock", badge)

    def test_sidebar_active_icon_tiles_remain_neutral(self):
        project_root = Path(__file__).parents[1]
        styles = (project_root / "public" / "static" / "css" / "mobile-app.css").read_text(
            encoding="utf-8"
        )

        self.assertIn(
            '.nav-link[aria-current="page"] .ico { background: var(--surface-subtle); color: var(--brand); }',
            styles,
        )
        self.assertIn(
            ".who.on .ico { background: var(--surface-subtle); color: var(--brand); }", styles
        )

    def test_catalogue_export_is_csv(self):
        with patch(
            "app.routes.inventory.query_all",
            return_value=[{"name": "Projector", "description": "AV", "is_active": 1}],
        ):
            response = self.client.get("/inventory/catalogue.csv")

        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response.content_type)
        self.assertIn(b"Projector", response.data)

    def test_catalogue_export_neutralizes_formula_cells(self):
        with patch(
            "app.routes.inventory.query_all",
            return_value=[{"name": "=HYPERLINK(1)", "description": "-2", "is_active": 1}],
        ):
            response = self.client.get("/inventory/catalogue.csv")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"'=HYPERLINK(1)", response.data)
        self.assertIn(b"'-2", response.data)

    def test_inventory_export_returns_filtered_csv(self):
        rows = [
            {
                "room_code": "101",
                "room_name": "Dorm 101",
                "section_name": "Dormitories",
                "level_name": "Ground",
                "item_name": "Projector",
                "expected": 2,
                "actual": 1,
            },
            {
                "room_code": "102",
                "room_name": "Dorm 102",
                "section_name": "Dormitories",
                "level_name": "First",
                "item_name": "Desk",
                "expected": 1,
                "actual": 1,
            },
            {
                "room_code": "201",
                "room_name": "Class 201",
                "section_name": "School",
                "level_name": "Ground",
                "item_name": "Chair",
                "expected": 10,
                "actual": None,
            },
        ]
        with patch("app.routes.inventory.query_all", return_value=rows):
            response = self.client.get(
                "/inventory/export.csv?section=Dormitories&floor=Ground&problems=1"
            )

        self.assertEqual(response.status_code, 200)
        csv_text = response.get_data(as_text=True).lstrip("\ufeff")
        self.assertIn("hvr-inventory-overview.csv", response.headers["Content-Disposition"])
        self.assertIn("101,Dorm 101,Dormitories,Ground,Projector,2,1,-1", csv_text)
        self.assertNotIn("102,Dorm 102", csv_text)
        self.assertNotIn("201,Class 201", csv_text)

    def test_desktop_table_browser_uses_fixed_page_size(self):
        script = (Path(__file__).parents[1] / "public" / "static" / "JS" / "app.js").read_text(
            encoding="utf-8"
        )

        self.assertIn("const desktopPageSize = 25;", script)
        self.assertIn("const pageSize = isMobile ? 5 : desktopPageSize;", script)
        self.assertIn("matchingRows.length / desktopPageSize", script)
        self.assertNotIn("const pageSize = isMobile ? 5 : Math.max(total, 1);", script)

    def test_supabase_health_check_uses_dashboard_stats_helper(self):
        script = (Path(__file__).parents[1] / "scripts" / "check_supabase.py").read_text(
            encoding="utf-8"
        )

        self.assertIn("d._get_dashboard_stats()", script)
        self.assertNotIn("d._get_admin_stats()", script)

    def test_duplicate_catalogue_names_are_rejected_case_insensitively(self):
        with patch("app.routes.inventory.query_one", return_value={"id": 2}):
            response = self.client.post(
                "/inventory/item-types",
                data={"_csrf": "test-token", "name": "projector", "description": ""},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/inventory#catalogue")

    def test_inventory_deactivation_can_be_undone(self):
        with (
            patch(
                "app.routes.inventory.query_one", return_value={"name": "Projector", "is_active": 1}
            ),
            patch("app.routes.inventory.execute") as execute,
            patch("app.routes.inventory.audit"),
        ):
            response = self.client.post(
                "/inventory/item-types/2/active",
                data={"_csrf": "test-token", "is_active": "0"},
            )
            self.assertEqual(response.status_code, 302)
            with self.client.session_transaction() as session:
                self.assertEqual(session["_inventory_status_undo"], {"item_id": 2, "is_active": 1})

            response = self.client.post(
                "/inventory/item-types/2/undo-status",
                data={"_csrf": "test-token"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(execute.call_count, 2)
        with self.client.session_transaction() as session:
            self.assertNotIn("_inventory_status_undo", session)

    def test_staff_cannot_view_inventory(self):
        with self.client.session_transaction() as session:
            session["role"] = "STAFF"

        response = self.client.get("/inventory")

        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
