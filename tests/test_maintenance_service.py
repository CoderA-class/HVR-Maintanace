import unittest
from unittest.mock import patch

from app.services.maintenance_service import get_tickets, update_ticket_status


class MaintenanceServiceTests(unittest.TestCase):
    @patch("app.services.maintenance_service.query_all", return_value=[])
    def test_done_filter_includes_closed_and_resolved_database_statuses(self, query_all):
        _, selected = get_tickets("DONE")

        self.assertEqual(selected, "DONE")
        self.assertEqual(query_all.call_args.args[1], ())
        self.assertIn("('CLOSED', 'RESOLVED')", query_all.call_args.args[0])

    @patch("app.services.maintenance_service.audit")
    @patch("app.services.maintenance_service.execute", return_value=1)
    def test_mark_done_uses_closed_storage_status(self, execute, _audit):
        self.assertTrue(update_ticket_status(41, "DONE"))

        self.assertEqual(execute.call_args.args[1], ("CLOSED", "DONE", 41))


if __name__ == "__main__":
    unittest.main()
