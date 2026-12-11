"""When checks are due.

Condition checks happen twice a year (H1 = Jan-Jun, H2 = Jul-Dec).
Inspections happen four times a year (Q1..Q4).
A room is "done" for a period when a SUBMITTED check of that type exists
with submitted_at inside the period.
"""

from datetime import date, datetime, timedelta, timezone

CONDITION = "CONDITION"
INSPECTION = "INSPECTION"

LABELS = {CONDITION: "Condition check", INSPECTION: "Inspection"}
PER_YEAR = {CONDITION: 2, INSPECTION: 4}


def today_utc() -> date:
    return datetime.now(timezone.utc).date()


def period(kind: str, today: date | None = None) -> dict:
    today = today or today_utc()
    months = 12 // PER_YEAR[kind]
    index = (today.month - 1) // months
    start_month = index * months + 1
    start = date(today.year, start_month, 1)
    end_month = start_month + months
    end = date(today.year + 1, 1, 1) if end_month > 12 else date(today.year, end_month, 1)
    due = end - timedelta(days=1)
    prefix = "H" if kind == CONDITION else "Q"
    return {
        "kind": kind,
        "label": f"{prefix}{index + 1} {today.year}",
        "start": datetime(start.year, start.month, start.day),
        "due": due,
        "days_left": (due - today).days,
    }
