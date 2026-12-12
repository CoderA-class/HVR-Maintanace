"""When checks are due.

Condition checks happen twice a year (H1 = Jan-Jun, H2 = Jul-Dec).
Inspections happen four times a year (Q1..Q4).
A room is "done" for a period when a SUBMITTED check of that type exists
with submitted_at inside the period.
"""

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

CONDITION = "CONDITION"
INSPECTION = "INSPECTION"

LABELS = {CONDITION: "Condition check", INSPECTION: "Inspection"}
PER_YEAR = {CONDITION: 2, INSPECTION: 4}
SAST = ZoneInfo("Africa/Johannesburg")


def today_utc() -> date:
    """Return the calendar date used by staff in South Africa."""
    return datetime.now(SAST).date()


def local_midnight_utc(day: date) -> datetime:
    """Convert local midnight to a naive UTC timestamp for database comparisons."""
    return datetime.combine(day, time.min, tzinfo=SAST).astimezone(timezone.utc).replace(tzinfo=None)


def sast_datetime(value: datetime) -> datetime:
    """Treat naive database timestamps as UTC and convert them to South African time."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(SAST)


def format_sast(value: datetime | None, format_string: str = "%Y-%m-%d %H:%M") -> str:
    if value is None:
        return ""
    return sast_datetime(value).strftime(format_string)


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
        "start": local_midnight_utc(start),
        "due": due,
        "days_left": (due - today).days,
    }
