# Changelog

## Vercel and Supabase Storage

- Moved static assets and the service worker to Vercel's `public/` layout; added the London function configuration and reduced the serverless runtime dependency set.
- Added private Supabase Storage support for direct, offline-resumable check-photo uploads and uploaded floorplans, plus resumable local-file migration utilities and matching database constraints.
- Added deployment and bucket setup instructions, and replaced server-side QR photo decoding with browser `BarcodeDetector` to remove OpenCV from runtime dependencies.

## Production readiness

- Fixed inventory overview CSV exports and added formula-injection protection; corrected the Supabase health-check helper and desktop pagination.
- Added content-hashed static asset URLs, runtime stale-while-revalidate floorplan caching, and private Storage for uploaded floorplans.
- Hardened production startup, host validation, CSRF feedback, logout cleanup, session invalidation, CSP/COOP headers, request throttling, and room/report authorization.
- Added accessible toast notifications, structured rotating logs, liveness/readiness routes, dual-backend migrations, deployment documentation, and CI tooling.