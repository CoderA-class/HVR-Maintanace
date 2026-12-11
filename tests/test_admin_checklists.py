import os
import time
import unittest
from pathlib import Path
from unittest.mock import patch


class AdminChecklistTests(unittest.TestCase):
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

    def test_checklist_page_lists_both_item_types_and_add_forms(self):
        with patch(
            "app.routes.admin.query_all",
            side_effect=[
                [{"id": 1, "name": "Floors", "is_active": 1}],
                [{"id": 2, "category": "Safety", "name": "Exits clear", "is_active": 1}],
                [{"id": 1, "name": "Good"}, {"id": 2, "name": "Fair"}],
            ],
        ):
            response = self.client.get("/admin/checklists")

        self.assertEqual(response.status_code, 200)
        markup = response.get_data(as_text=True)
        self.assertIn("Condition check items", markup)
        self.assertIn("Inspection items", markup)
        self.assertIn("Floors", markup)
        self.assertIn("Exits clear", markup)
        self.assertIn('name="action" value="add_condition"', markup)
        self.assertIn('name="action" value="add_inspection"', markup)
        self.assertIn('id="condition-add" class="modal checklist-add-modal"', markup)
        self.assertIn('id="inspection-add" class="modal checklist-add-modal"', markup)
        self.assertIn('data-dialog-open="condition-add"', markup)
        self.assertIn('data-dialog-open="inspection-add"', markup)
        self.assertNotIn('<details id="condition-add"', markup)
        self.assertNotIn('<details id="inspection-add"', markup)
        self.assertIn("How staff see this", markup)
        self.assertIn('data-checklist-tab="condition"', markup)
        self.assertIn(">Checklist items</span>", markup)

    def test_inspection_categories_use_full_width_single_column(self):
        styles = Path(__file__).parents[1] / "public" / "static" / "css" / "mobile-app.css"
        stylesheet = styles.read_text(encoding="utf-8")

        self.assertIn(
            ".checklist-category-list { display: grid; flex: 1 1 auto; min-height: 0; grid-template-columns: minmax(0, 1fr);",
            stylesheet,
        )
        self.assertIn(".checklist-category .checklist-table-wrap { width: 100%; }", stylesheet)

    def test_mobile_checklist_items_use_clear_cards_and_keep_table_headers_accessible(self):
        project_root = Path(__file__).parents[1]
        stylesheet = (project_root / "public" / "static" / "css" / "mobile-app.css").read_text(
            encoding="utf-8"
        )
        shared_stylesheet = (project_root / "public" / "static" / "css" / "app.css").read_text(
            encoding="utf-8"
        )
        template = (project_root / "app" / "templates" / "admin_checklists_v2.html").read_text(
            encoding="utf-8"
        )

        self.assertIn(".sr, .sr-only {", shared_stylesheet)
        self.assertIn(".checklist-table thead {", stylesheet)
        self.assertIn(".checklist-table tbody { display: grid; gap: 10px; }", stylesheet)
        self.assertIn(".checklist-rename-form {", stylesheet)
        self.assertIn("grid-template-columns: 44px minmax(0, 1fr) auto;", stylesheet)
        self.assertIn('class="checklist-order-label"', template)
        self.assertIn(".checklist-cell-status .muted", stylesheet)

    def test_checklist_search_hides_categories_without_matching_items(self):
        script = (
            Path(__file__).parents[1] / "public" / "static" / "JS" / "admin_checklists.js"
        ).read_text(encoding="utf-8")

        self.assertIn("[data-checklist-category]", script)
        self.assertIn("categoryGroup.hidden = query.length > 0 && !hasVisibleRows", script)

    def test_admin_can_add_a_condition_item(self):
        cursor = patch("app.routes.admin.transaction")
        transaction = cursor.start()
        self.addCleanup(cursor.stop)
        transaction.return_value.__enter__.return_value.fetchone.return_value = (2,)

        with (
            patch("app.routes.admin.query_one", return_value=None),
            patch("app.routes.admin.audit"),
        ):
            response = self.client.post(
                "/admin/checklists",
                data={"_csrf": "test-token", "action": "add_condition", "name": "Windows"},
            )

        self.assertEqual(response.status_code, 302)
        execute_calls = transaction.return_value.__enter__.return_value.execute.call_args_list
        insert_call = next(
            call for call in execute_calls if "INSERT INTO dbo.condition_items" in call.args[0]
        )
        self.assertEqual(insert_call.args[1:], ("Windows", 2))

    def test_admin_can_add_a_categorized_inspection_item(self):
        with (
            patch("app.routes.admin.query_one", return_value=None),
            patch("app.routes.admin.transaction") as transaction,
            patch("app.routes.admin.audit"),
        ):
            transaction.return_value.__enter__.return_value.fetchone.return_value = (4,)
            response = self.client.post(
                "/admin/checklists",
                data={
                    "_csrf": "test-token",
                    "action": "add_inspection",
                    "category": "Safety",
                    "name": "Fire extinguishers in date",
                },
            )

        self.assertEqual(response.status_code, 302)
        execute_calls = transaction.return_value.__enter__.return_value.execute.call_args_list
        insert_call = next(
            call for call in execute_calls if "INSERT INTO dbo.inspection_items" in call.args[0]
        )
        self.assertEqual(insert_call.args[1:], ("Safety", "Fire extinguishers in date", 4))

    def test_admin_can_add_several_condition_items(self):
        with (
            patch("app.routes.admin.query_one", return_value=None),
            patch("app.routes.admin.transaction") as transaction,
            patch("app.routes.admin.audit"),
        ):
            transaction.return_value.__enter__.return_value.fetchone.return_value = (4,)
            response = self.client.post(
                "/admin/checklists",
                data={"_csrf": "test-token", "action": "add_condition", "names": "Windows\nDoors"},
            )

        self.assertEqual(response.status_code, 302)
        inserts = [
            call
            for call in transaction.return_value.__enter__.return_value.execute.call_args_list
            if "INSERT INTO dbo.condition_items" in call.args[0]
        ]
        self.assertEqual([call.args[1:] for call in inserts], [("Windows", 4), ("Doors", 5)])

    def test_admin_can_rename_a_checklist_item(self):
        with (
            patch("app.routes.admin.query_one", return_value=None),
            patch("app.routes.admin.transaction") as transaction,
            patch("app.routes.admin.audit"),
        ):
            response = self.client.post(
                "/admin/checklists",
                data={
                    "_csrf": "test-token",
                    "action": "rename_condition",
                    "item_id": "4",
                    "name": "Window locks",
                },
            )

        self.assertEqual(response.status_code, 302)
        update = transaction.return_value.__enter__.return_value.execute.call_args
        self.assertIn("UPDATE dbo.condition_items SET name", update.args[0])
        self.assertEqual(update.args[1:], ("Window locks", 4))

    def test_admin_can_reorder_condition_items(self):
        with patch("app.routes.admin.transaction") as transaction, patch("app.routes.admin.audit"):
            cursor = transaction.return_value.__enter__.return_value
            cursor.fetchall.return_value = [(1,), (2,)]
            response = self.client.post(
                "/admin/checklists",
                data={"_csrf": "test-token", "action": "reorder_condition", "item_ids": ["2", "1"]},
                headers={"X-Requested-With": "XMLHttpRequest"},
            )

        self.assertEqual(response.status_code, 204)
        updates = [
            call
            for call in cursor.execute.call_args_list
            if "UPDATE dbo.condition_items SET sort_order" in call.args[0]
        ]
        self.assertEqual([call.args[1:] for call in updates], [(10, 2), (20, 1)])

    def test_invalid_undo_session_data_is_rejected_before_dynamic_sql(self):
        with self.client.session_transaction() as session:
            session["_checklist_status_undo"] = {
                "kind": "unexpected-table",
                "item_id": "not-an-id",
                "is_active": "1",
            }
        with patch("app.routes.admin.transaction") as transaction:
            response = self.client.post(
                "/admin/checklists",
                data={"_csrf": "test-token", "action": "undo_status"},
            )

        self.assertEqual(response.status_code, 400)
        transaction.assert_not_called()

    def test_checklist_deactivation_can_be_undone(self):
        with (
            patch("app.routes.admin.query_one", return_value={"id": 4, "is_active": 1}),
            patch("app.routes.admin.transaction") as transaction,
            patch("app.routes.admin.audit"),
        ):
            response = self.client.post(
                "/admin/checklists",
                data={
                    "_csrf": "test-token",
                    "action": "set_condition_active",
                    "item_id": "4",
                    "is_active": "0",
                },
            )
            self.assertEqual(response.status_code, 302)
            with self.client.session_transaction() as session:
                self.assertEqual(
                    session["_checklist_status_undo"],
                    {"kind": "condition", "item_id": 4, "is_active": 1},
                )

            response = self.client.post(
                "/admin/checklists",
                data={"_csrf": "test-token", "action": "undo_status"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(transaction.return_value.__enter__.return_value.execute.call_count, 2)
        with self.client.session_transaction() as session:
            self.assertNotIn("_checklist_status_undo", session)

    def test_admin_can_deactivate_an_item_without_deleting_it(self):
        with (
            patch("app.routes.admin.query_one", return_value={"id": 3, "is_active": 1}),
            patch("app.routes.admin.transaction") as transaction,
            patch("app.routes.admin.audit"),
        ):
            response = self.client.post(
                "/admin/checklists",
                data={
                    "_csrf": "test-token",
                    "action": "set_condition_active",
                    "item_id": "3",
                    "is_active": "0",
                },
            )

        self.assertEqual(response.status_code, 302)
        execute_calls = transaction.return_value.__enter__.return_value.execute.call_args_list
        update_call = next(
            call for call in execute_calls if "UPDATE dbo.condition_items" in call.args[0]
        )
        self.assertEqual(update_call.args[1:], (0, 3))

    def test_staff_cannot_manage_checklist_items(self):
        with self.client.session_transaction() as session:
            session["role"] = "STAFF"

        response = self.client.get("/admin/checklists")

        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
