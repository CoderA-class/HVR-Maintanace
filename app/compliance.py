from app.db import query_all
from app.periods import CONDITION, INSPECTION, period


def compliance_rows() -> tuple[list[dict], dict, dict]:
    """Every room with the date its condition check / inspection was done this period (or None)."""
    cond = period(CONDITION)
    insp = period(INSPECTION)
    rows = query_all(
        """
        SELECT l.code,
               s.name AS section_name,
               f.level_name,
               (SELECT TOP 1 c.check_id FROM dbo.checks c
                 WHERE c.location_id = l.location_id AND c.status = 'SUBMITTED'
                   AND c.check_type = ? AND c.submitted_at >= ?
                 ORDER BY c.submitted_at DESC, c.check_id DESC) AS condition_check_id,
               (SELECT TOP 1 c.submitted_at FROM dbo.checks c
                 WHERE c.location_id = l.location_id AND c.status = 'SUBMITTED'
                   AND c.check_type = ? AND c.submitted_at >= ?
                 ORDER BY c.submitted_at DESC, c.check_id DESC) AS condition_done,
               (SELECT TOP 1 c.check_id FROM dbo.checks c
                 WHERE c.location_id = l.location_id AND c.status = 'SUBMITTED'
                   AND c.check_type = ? AND c.submitted_at >= ?
                 ORDER BY c.submitted_at DESC, c.check_id DESC) AS inspection_check_id,
               (SELECT TOP 1 c.submitted_at FROM dbo.checks c
                 WHERE c.location_id = l.location_id AND c.status = 'SUBMITTED'
                   AND c.check_type = ? AND c.submitted_at >= ?
                 ORDER BY c.submitted_at DESC, c.check_id DESC) AS inspection_done
        FROM dbo.locations l
        JOIN dbo.floors f   ON f.floor_id = l.floor_id
        JOIN dbo.sections s ON s.section_id = f.section_id
        WHERE l.is_active = 1
        ORDER BY s.sort_order, f.sort_order, l.code
        """,
        (
            CONDITION,
            cond["start"],
            CONDITION,
            cond["start"],
            INSPECTION,
            insp["start"],
            INSPECTION,
            insp["start"],
        ),
    )
    return rows, cond, insp
