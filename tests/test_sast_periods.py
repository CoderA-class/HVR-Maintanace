import unittest
from datetime import date, datetime

from app.periods import CONDITION, period, local_midnight_utc, sast_datetime


class SouthAfricanTimeTests(unittest.TestCase):
    def test_january_period_starts_at_sast_midnight(self):
        boundary = local_midnight_utc(date(2026, 1, 1))

        self.assertEqual(boundary, datetime(2025, 12, 31, 22))
        self.assertEqual(sast_datetime(boundary).date(), date(2026, 1, 1))
        self.assertEqual(period(CONDITION, date(2026, 1, 1))["start"], boundary)


if __name__ == "__main__":
    unittest.main()