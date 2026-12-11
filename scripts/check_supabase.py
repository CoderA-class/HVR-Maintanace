"""Check that this app can talk to Supabase. Run from the project root:

    python -m scripts.check_supabase

It never prints your password. It runs the app's real queries through the
SQL Server -> PostgreSQL translator, so a pass means the pages will load.
"""

import os
import sys
import traceback
from urllib.parse import urlsplit

from dotenv import load_dotenv

load_dotenv()
os.environ["DATABASE_BACKEND"] = "supabase"  # force for this check

from app.db import get_connection, query_all, query_one  # noqa: E402

EXPECTED = [
    "roles",
    "sections",
    "location_types",
    "condition_states",
    "users",
    "floors",
    "condition_items",
    "inspection_items",
    "item_types",
    "locations",
    "checks",
    "tickets",
    "location_inventory",
    "check_condition_results",
    "check_inventory_results",
    "inspection_results",
    "audit_log",
    "check_images",
]
failed = 0


def step(name, fn):
    global failed
    try:
        detail = fn()
        print(f"  OK    {name}" + (f"  ({detail})" if detail else ""))
    except Exception as exc:  # noqa: BLE001
        failed += 1
        print(f"  FAIL  {name}: {type(exc).__name__}: {exc}")
        if os.getenv("DEBUG"):
            traceback.print_exc()


url = os.getenv("SUPABASE_DB_URL", "").strip()
print("1. Configuration")
if not url:
    sys.exit("  FAIL  SUPABASE_DB_URL is empty in .env")
parts = urlsplit(url)
print(f"  host={parts.hostname} port={parts.port} user={parts.username}")
if parts.hostname and parts.hostname.startswith("db.") and parts.hostname.endswith(".supabase.co"):
    print(
        "  WARN  This is the DIRECT host (IPv6 only on many plans). Use the Transaction pooler URI "
        "(host ...pooler.supabase.com, port 6543) from Connect in the dashboard."
    )
if "[YOUR-PASSWORD]" in url or "password@" in url:
    print("  WARN  The URI still looks like it contains a placeholder password.")

print("2. Connection")


def connect():
    c = get_connection(timeout=10, backend="supabase")
    cur = c.cursor()
    cur.execute("select version()")
    v = cur.fetchone()[0]
    c.close()
    return v.split(",")[0]


step("connect + SELECT version()", connect)

print("3. Schema")


def tables():
    have = {
        r["table_name"]
        for r in query_all(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'dbo'"
        )
    }
    missing = [t for t in EXPECTED if t not in have]
    if missing:
        raise RuntimeError("missing tables: " + ", ".join(missing) + "  -> run supabase/schema.sql")
    return f"{len(have)} tables"


step("dbo tables exist", tables)
step(
    "dbo.vw_location_status view",
    lambda: f"{len(query_all('SELECT * FROM dbo.vw_location_status'))} rows",
)

print("4. Data")


def count(t):
    return lambda: query_one(f"SELECT COUNT(*) AS n FROM dbo.{t}")["n"]


for t in (
    "roles",
    "users",
    "floors",
    "locations",
    "condition_states",
    "condition_items",
    "inspection_items",
):
    step(f"dbo.{t}", count(t))
step(
    "an active ADMIN user exists",
    lambda: (
        query_one(
            "SELECT COUNT(*) AS n FROM dbo.users u JOIN dbo.roles r ON r.role_id=u.role_id "
            "WHERE r.code='ADMIN' AND u.is_active=1"
        )["n"]
        or (_ for _ in ()).throw(
            RuntimeError("none - run: python -m scripts.create_user <name> --role ADMIN")
        )
    ),
)

print("5. The app's own queries")
from app.compliance import compliance_rows  # noqa: E402
from app.services import dashboard_service as d  # noqa: E402
from app.services.maintenance_service import get_tickets  # noqa: E402

step("dashboard floors", lambda: len(d.get_floors()))
step("room statuses", lambda: len(d.get_room_statuses()))
step("dashboard stats", lambda: d._get_dashboard_stats())
step("monthly chart (recursive CTE)", lambda: len(d._get_monthly_checks()[0]))
step("recent reports (UNION)", lambda: len(d._get_recent_reports()))
step("compliance schedule", lambda: len(compliance_rows()[0]))
step("maintenance tickets", lambda: len(get_tickets("all")[0]))
first = query_one("SELECT code FROM dbo.locations ORDER BY code")
if first:
    step(f"room detail ({first['code']})", lambda: bool(d.get_room_detail(first["code"])))

print()
print(
    "ALL GOOD - start the app."
    if not failed
    else f"{failed} check(s) failed - fix the first FAIL above and re-run."
)
sys.exit(1 if failed else 0)
