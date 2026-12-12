import unittest
from datetime import date, datetime
from unittest.mock import patch

from flask import Flask

from app.db import translate_sql_for_supabase
from app.periods import local_midnight_utc
from app.routes.exports import _report_records


class ReportPaginationTests(unittest.TestCase):
    def test_reports_use_sast_date_boundaries_and_server_pagination(self):
        rows = [
            {"record_id": 51, "submitted_at": datetime(2026, 1, 1, 0), "record_type": "TICKET"}
        ]
        app = Flask(__name__)
        with app.test_request_context(
            "/reports?page=3&from=2026-01-01&to=2026-01-01&type=all"
        ), patch("app.routes.exports.query_all", side_effect=[[{"total": 101}], rows]) as query:
            result = _report_records()

        self.assertEqual(result[0], rows)
        self.assertEqual(result[-1]["page"], 3)
        self.assertEqual(result[-1]["pages"], 3)
        expected_start = local_midnight_utc(date(2026, 1, 1))
        expected_end = local_midnight_utc(date(2026, 1, 2))
        self.assertEqual(
            query.call_args_list[1].args[1],
            (expected_start, expected_end, expected_start, expected_end, 100, 150),
        )
        translated = translate_sql_for_supabase(query.call_args_list[1].args[0])
        self.assertIn("ROW_NUMBER() OVER", translated)
        self.assertIn("WHERE page_row > %s AND page_row <= %s", translated)

    def test_done_ticket_filter_includes_closed_and_resolved(self):
        app = Flask(__name__)
        with app.test_request_context("/reports?type=TICKET&status=DONE"), patch(
            "app.routes.exports.query_all", side_effect=[[{"total": 0}], []]
        ) as query:
            _report_records()

        sql = query.call_args_list[1].args[0]
        self.assertIn("t.status IN ('CLOSED', 'RESOLVED')", sql)
        self.assertNotIn("t.status = ?", sql)


if __name__ == "__main__":
    unittest.main()