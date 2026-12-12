import unittest
from datetime import datetime
from unittest.mock import patch

from app.db import translate_sql_for_supabase
from app.periods import local_midnight_utc, today_utc
from app.services.dashboard_service import _get_monthly_checks, _get_recent_reports


class DashboardServiceTests(unittest.TestCase):
    def test_monthly_query_uses_local_month_start_and_translates(self):
        rows = [
            {
                "month_start": datetime(2026, 1, 1),
                "inspections": 2,
                "condition_checks": 1,
            }
        ]
        with patch("app.services.dashboard_service.query_all", return_value=rows) as query:
            _get_monthly_checks()

        current_month = today_utc().replace(day=1)
        self.assertEqual(query.call_args.args[1], (local_midnight_utc(current_month),))
        translated = translate_sql_for_supabase(query.call_args.args[0])
        self.assertIn("WITH RECURSIVE", translated.upper())
        self.assertIn("%s AS current_month", translated)

    def test_recent_reports_limit_each_union_branch_before_combining(self):
        with patch("app.services.dashboard_service.query_all", return_value=[]) as query:
            _get_recent_reports()

        translated = translate_sql_for_supabase(query.call_args.args[0])
        self.assertGreaterEqual(translated.upper().count("LIMIT 4"), 3)


if __name__ == "__main__":
    unittest.main()