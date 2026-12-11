from concurrent.futures import ThreadPoolExecutor

from app.db import query_all, query_one


def get_floors() -> list[dict]:
    return query_all(
        """
        SELECT s.code AS section_code, s.name AS section_name,
               f.level_code, f.level_name, f.svg_key
        FROM dbo.floors f
        JOIN dbo.sections s ON s.section_id = f.section_id
        WHERE s.code <> 'kitchen'
        ORDER BY s.sort_order, f.sort_order
        """
    )


def get_room_statuses() -> dict[str, str]:
    rows = query_all("SELECT code, status FROM dbo.vw_location_status")
    return {row["code"]: row["status"] for row in rows}


def _last_checks_by_type(location_id: int) -> tuple[dict | None, dict | None, dict | None]:
    rows = query_all(
        """
        WITH ranked AS (
            SELECT check_id, check_type, submitted_at, inspector_name, witness_name,
                   ROW_NUMBER() OVER (
                       PARTITION BY check_type
                       ORDER BY submitted_at DESC, check_id DESC
                   ) AS type_rank
            FROM dbo.checks
            WHERE location_id = ? AND status = 'SUBMITTED'
        )
        SELECT check_id, check_type, submitted_at, inspector_name, witness_name
        FROM ranked
        WHERE type_rank = 1
        ORDER BY submitted_at DESC, check_id DESC
        """,
        (location_id,),
    )
    last_condition = next((row for row in rows if row["check_type"] == "CONDITION"), None)
    last_inspection = next((row for row in rows if row["check_type"] == "INSPECTION"), None)
    latest_check = rows[0] if rows else None
    return last_condition, last_inspection, latest_check


def _format_date(value) -> str | None:
    return value.strftime("%Y-%m-%d") if value else None


def get_room_detail(code: str) -> dict | None:
    location = query_one(
        """
        SELECT l.location_id, l.code, l.name, l.occupant_name, v.status,
               s.code AS section_code, f.level_code
        FROM dbo.locations l
        JOIN dbo.floors f   ON f.floor_id = l.floor_id
        JOIN dbo.sections s ON s.section_id = f.section_id
        LEFT JOIN dbo.vw_location_status v ON v.location_id = l.location_id
        WHERE l.code = ?
        """,
        (code,),
    )
    if location is None:
        return None

    location_id = location["location_id"]

    with ThreadPoolExecutor(max_workers=4) as executor:
        checks_future = executor.submit(_last_checks_by_type, location_id)
        tickets_future = executor.submit(
            query_all,
            "SELECT title, status FROM dbo.tickets "
            "WHERE location_id = ? AND status IN ('OPEN','IN_PROGRESS') "
            "ORDER BY created_at DESC",
            (location_id,),
        )
        last_condition, last_inspection, latest_check = checks_future.result()

        condition_id = last_condition["check_id"] if last_condition else None
        inspection_id = last_inspection["check_id"] if last_inspection else None
        latest_check_id = latest_check["check_id"] if latest_check else None

        condition_future = (
            executor.submit(
                query_all,
                """
                SELECT ci.name AS item, cs.name AS state
                FROM dbo.check_condition_results r
                JOIN dbo.condition_items ci  ON ci.condition_item_id = r.condition_item_id
                JOIN dbo.condition_states cs ON cs.state_id = r.state_id
                WHERE r.check_id = ?
                ORDER BY ci.sort_order, ci.name
                """,
                (condition_id,),
            )
            if condition_id
            else None
        )
        inspection_future = (
            executor.submit(
                query_all,
                """
                SELECT ii.name AS item, r.result, r.note
                FROM dbo.inspection_results r
                JOIN dbo.inspection_items ii ON ii.inspection_item_id = r.inspection_item_id
                WHERE r.check_id = ?
                ORDER BY ii.sort_order, ii.name
                """,
                (inspection_id,),
            )
            if inspection_id
            else None
        )
        inventory_future = executor.submit(
            query_all,
            """
            SELECT it.name AS item, it.description, li.expected_qty AS expected,
                   r.actual_qty AS actual, r.note
            FROM dbo.location_inventory li
            JOIN dbo.item_types it ON it.item_type_id = li.item_type_id
            LEFT JOIN dbo.check_inventory_results r
                   ON r.item_type_id = li.item_type_id AND r.check_id = ?
            WHERE li.location_id = ?
            ORDER BY it.name
            """,
            (latest_check_id, location_id),
        )

        condition = condition_future.result() if condition_future else []
        inspection = inspection_future.result() if inspection_future else []
        inventory = inventory_future.result()
        tickets = tickets_future.result()

    return {
        "room": location["code"],
        "name": location["name"],
        "occupant": location["occupant_name"],
        "status": location["status"] or "ok",
        "section": location["section_code"],
        "level": location["level_code"],
        "last_condition": (
            _format_date(last_condition["submitted_at"]) if last_condition else None
        ),
        "last_inspection": (
            _format_date(last_inspection["submitted_at"]) if last_inspection else None
        ),
        "last_condition_by": last_condition["inspector_name"] if last_condition else None,
        "last_inspection_by": last_inspection["inspector_name"] if last_inspection else None,
        "condition": condition,
        "inspection": inspection,
        "inventory": inventory,
        "tickets": tickets,
    }


def _get_dashboard_stats() -> dict:
    stats = query_one(
        """
        SELECT
            (SELECT COUNT(*) FROM dbo.locations WHERE is_active = 1) AS active_rooms,
            (SELECT COUNT(*) FROM dbo.checks
             WHERE status = 'SUBMITTED' AND check_type = 'INSPECTION') AS inspections,
            (SELECT COUNT(*) FROM dbo.checks
             WHERE status = 'SUBMITTED' AND check_type = 'CONDITION') AS condition_checks,
            (SELECT COUNT(*) FROM dbo.tickets
             WHERE status IN ('OPEN', 'IN_PROGRESS')) AS open_maintenance,
            (SELECT COUNT(*) FROM dbo.tickets WHERE status = 'OPEN') AS open_tickets,
            (SELECT COUNT(*) FROM dbo.tickets WHERE status = 'IN_PROGRESS') AS in_progress_tickets
        """
    )
    active_tickets = stats["open_tickets"] + stats["in_progress_tickets"]
    stats["open_percent"] = (
        round(stats["open_tickets"] / active_tickets * 100) if active_tickets else 0
    )
    stats["in_progress_percent"] = (
        round(stats["in_progress_tickets"] / active_tickets * 100) if active_tickets else 0
    )
    return stats


def _get_monthly_checks() -> tuple[list[dict], str]:
    rows = query_all(
        """
        ;WITH month_bounds AS (
            SELECT DATEFROMPARTS(YEAR(SYSUTCDATETIME()), MONTH(SYSUTCDATETIME()), 1) AS current_month
        ),
        month_series AS (
            SELECT current_month AS month_start
            FROM month_bounds
            UNION ALL
            SELECT DATEADD(month, -1, months.month_start)
            FROM month_series months
            CROSS JOIN month_bounds bounds
            WHERE months.month_start > DATEADD(month, -5, bounds.current_month)
        )
        SELECT months.month_start,
               SUM(CASE WHEN c.check_type = 'INSPECTION' THEN 1 ELSE 0 END) AS inspections,
               SUM(CASE WHEN c.check_type = 'CONDITION' THEN 1 ELSE 0 END) AS condition_checks
        FROM month_series months
        LEFT JOIN dbo.checks c
               ON c.submitted_at >= months.month_start
              AND c.submitted_at < DATEADD(month, 1, months.month_start)
              AND c.status = 'SUBMITTED'
        GROUP BY months.month_start
        ORDER BY months.month_start
        OPTION (MAXRECURSION 6)
        """
    )
    maximum = max(
        (max(row["inspections"], row["condition_checks"]) for row in rows),
        default=0,
    )
    chart = []
    for row in rows:
        inspections = row["inspections"]
        condition_checks = row["condition_checks"]
        month_start = row["month_start"]
        chart.append(
            {
                "label": month_start.strftime("%b"),
                "month": month_start.strftime("%B %Y"),
                "inspections": inspections,
                "condition_checks": condition_checks,
                "inspection_height": round(inspections / maximum * 100) if maximum else 0,
                "condition_height": round(condition_checks / maximum * 100) if maximum else 0,
            }
        )
    chart_description = "Completed inspections and condition checks over the last six months: "
    chart_description += "; ".join(
        f"{month['month']}: {month['inspections']} inspections, "
        f"{month['condition_checks']} condition checks"
        for month in chart
    )
    return chart, chart_description


def _get_recent_reports() -> list[dict]:
    return query_all(
        """
        SELECT TOP 4 report_type, record_id, submitted_at, room, summary,
                    status, person
        FROM (
            SELECT c.check_type AS report_type, c.check_id AS record_id,
                   c.submitted_at, l.code AS room,
                   COALESCE(NULLIF(LTRIM(RTRIM(c.notes)), ''),
                       CASE c.check_type WHEN 'INSPECTION' THEN 'Inspection completed'
                                         ELSE 'Condition check completed' END) AS summary,
                   c.status, c.inspector_name AS person
            FROM dbo.checks c
            JOIN dbo.locations l ON l.location_id = c.location_id
            WHERE c.status = 'SUBMITTED'

            UNION ALL

            SELECT 'TICKET' AS report_type, t.ticket_id AS record_id,
                   t.created_at AS submitted_at, l.code AS room,
                   CONCAT(
                       t.title,
                       CASE WHEN NULLIF(LTRIM(RTRIM(t.description)), '') IS NULL
                            THEN '' ELSE CONCAT(': ', t.description) END
                   ) AS summary,
                   CASE WHEN t.status IN ('CLOSED', 'RESOLVED')
                        THEN 'DONE' ELSE t.status END AS status,
                   COALESCE(u.full_name, u.username) AS person
            FROM dbo.tickets t
            JOIN dbo.locations l ON l.location_id = t.location_id
            LEFT JOIN dbo.users u ON u.user_id = t.created_by
        ) AS reports
        ORDER BY submitted_at DESC, record_id DESC
        """
    )


def get_dashboard_data(is_admin: bool) -> dict:
    if not is_admin:
        with ThreadPoolExecutor(max_workers=3) as executor:
            floors_future = executor.submit(get_floors)
            stats_future = executor.submit(_get_dashboard_stats)
            monthly_future = executor.submit(_get_monthly_checks)
            floors = floors_future.result()
            stats = stats_future.result()
            monthly_checks, monthly_checks_description = monthly_future.result()
        floor_map = {
            f"{floor['section_code']}|{floor['level_code']}": floor["svg_key"] for floor in floors
        }
        return {
            "floors": floors,
            "floor_map": floor_map,
            "can_check": True,
            "stats": stats,
            "monthly_checks": monthly_checks,
            "monthly_checks_description": monthly_checks_description,
            "recent_reports": [],
        }

    with ThreadPoolExecutor(max_workers=4) as executor:
        floors_future = executor.submit(get_floors)
        stats_future = executor.submit(_get_dashboard_stats)
        monthly_future = executor.submit(_get_monthly_checks)
        reports_future = executor.submit(_get_recent_reports)

        floors = floors_future.result()
        stats = stats_future.result()
        monthly_checks, monthly_checks_description = monthly_future.result()
        recent_reports = reports_future.result()

    floor_map = {
        f"{floor['section_code']}|{floor['level_code']}": floor["svg_key"] for floor in floors
    }
    return {
        "floors": floors,
        "floor_map": floor_map,
        "can_check": True,
        "stats": stats,
        "monthly_checks": monthly_checks,
        "monthly_checks_description": monthly_checks_description,
        "recent_reports": recent_reports,
    }
