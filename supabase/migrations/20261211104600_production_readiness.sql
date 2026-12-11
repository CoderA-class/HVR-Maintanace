ALTER TABLE dbo.users
    ADD COLUMN IF NOT EXISTS session_version integer NOT NULL DEFAULT 1;

ALTER TABLE dbo.locations
    ALTER COLUMN occupant_name TYPE varchar(500);

ALTER TABLE dbo.check_images
    DROP CONSTRAINT IF EXISTS check_images_storage_provider_check;
ALTER TABLE dbo.check_images
    DROP CONSTRAINT IF EXISTS ck_check_images_provider;
ALTER TABLE dbo.check_images
    ADD CONSTRAINT ck_check_images_provider CHECK (storage_provider = 'local');

CREATE OR REPLACE VIEW dbo.vw_location_status AS
WITH ranked_conditions AS (
    SELECT location_id, check_id, submitted_at,
           ROW_NUMBER() OVER (
               PARTITION BY location_id
               ORDER BY submitted_at DESC, check_id DESC
           ) AS row_number
    FROM dbo.checks
    WHERE status = 'SUBMITTED' AND check_type = 'CONDITION'
),
last_condition AS (
    SELECT location_id, check_id, submitted_at
    FROM ranked_conditions
    WHERE row_number = 1
),
worst AS (
    SELECT lc.location_id, MAX(cs.severity) AS severity
    FROM last_condition lc
    JOIN dbo.check_condition_results r ON r.check_id = lc.check_id
    JOIN dbo.condition_states cs ON cs.state_id = r.state_id
    GROUP BY lc.location_id
),
open_tickets AS (
    SELECT location_id, COUNT(*) AS n
    FROM dbo.tickets
    WHERE status IN ('OPEN', 'IN_PROGRESS')
    GROUP BY location_id
),
last_any AS (
    SELECT location_id, MAX(submitted_at) AS last_check_at
    FROM dbo.checks
    WHERE status = 'SUBMITTED'
    GROUP BY location_id
)
SELECT l.location_id,
       l.code,
       la.last_check_at,
       CASE
           WHEN COALESCE(w.severity, 0) >= 2 THEN 'bad'
           WHEN lc.submitted_at IS NULL
                OR lc.submitted_at < timezone('UTC', now()) - INTERVAL '190 days'
               THEN 'stale'
           WHEN COALESCE(w.severity, 0) = 1 OR COALESCE(t.n, 0) > 0 THEN 'warn'
           ELSE 'ok'
       END AS status
FROM dbo.locations l
LEFT JOIN last_condition lc ON lc.location_id = l.location_id
LEFT JOIN worst w ON w.location_id = l.location_id
LEFT JOIN open_tickets t ON t.location_id = l.location_id
LEFT JOIN last_any la ON la.location_id = l.location_id;