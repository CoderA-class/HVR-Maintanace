# Changelog

## Production readiness

- Fixed inventory overview CSV exports and added formula-injection protection; corrected the Supabase health-check helper and desktop pagination.
- Added content-hashed static asset URLs, runtime stale-while-revalidate floorplan caching, and instance-backed uploaded floorplans.
- Hardened production startup, host validation, CSRF feedback, logout cleanup, session invalidation, CSP/COOP headers, request throttling, and room/report authorization.
- Added accessible toast notifications, structured rotating logs, liveness/readiness routes, dual-backend migrations, deployment documentation, and CI tooling.