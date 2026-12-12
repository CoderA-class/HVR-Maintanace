# Scope of Requirements — HVR Maintenance

| Document field | Value |
|---|---|
| Version | 1.0 |
| Status | Current-state requirements baseline |
| Baseline date | 12 December 2026 |
| Product | HVR Maintenance |

## 1. Purpose

HVR Maintenance is a mobile-friendly web application for managing rooms and maintenance activity at a school hostel. This document defines the product boundary, intended users, capabilities, operating constraints, and criteria for considering the current scope satisfied. It records the implemented product baseline; it is not a promise of service levels or a substitute for stakeholder approval of future changes.

## 2. Objectives

- Give hostel staff a consistent way to complete room condition checks and inspections.
- Keep room, inventory, inspection, and maintenance information available to authorized users in one application.
- Help administrators identify rooms requiring attention and track completion for each scheduled period.
- Support check work on mobile devices, including drafting and queuing submissions when connectivity is interrupted.
- Provide reports and exports for operational follow-up and record keeping.

## 3. Scope boundary

### In scope

- Authenticated, role-based access for Staff and Admin users.
- Hostel sections, floors, rooms, room QR codes, floorplans, and room lookup.
- Scheduled condition checks and inspections, including response data, signatures, and optional photo evidence.
- Room inventory counts and administrator-managed inventory definitions.
- Maintenance tickets arising from reported problems or failed inspection items.
- Dashboard, schedule, report, export, and audit-log workflows.
- Administrator management of users, rooms, floorplans, and checklist definitions.
- Installable progressive web app behavior, local drafts, and queued offline submissions.
- English and Afrikaans interface support for core workflows.
- Deployment using the supported database and storage configuration.

### Out of scope

- Public self-registration or public access to hostel records.
- A separate native iOS or Android application.
- Cross-device synchronization of unsent drafts; drafts and queued work are stored in the browser on the device where they were created.
- Full application operation while offline. Cached floorplans and locally saved check work may be available, but server-backed pages, reports, and account actions require connectivity.
- Contractor dispatch, purchasing, billing, parts ordering, or a full computerized maintenance-management system.
- Email, SMS, or push-notification delivery unless separately specified and implemented.
- Legal, regulatory, or retention-policy guarantees that have not been separately established by the organization.

## 4. Users and permissions

### Staff

Staff members sign in to access assigned application workflows. They can locate rooms, complete and submit checks, record inventory counts, report room problems, and view information permitted by the application. Staff cannot manage users, system-wide checklists, or other administrator-only configuration.

### Admin

Administrators can use staff workflows and manage users, room details, floorplans, checklists, inventory definitions, maintenance records, and reports. Administrative pages and actions must be restricted to authenticated users with the Admin role.

### System operator

The system operator configures hosting, database connectivity, storage buckets, secrets, migrations, backups, and monitoring. This is an operational responsibility rather than a separate application role.

## 5. Functional requirements

Requirements below describe expected application behavior. `MUST` denotes a baseline requirement for the current product scope.

### Accounts and access

- **FR-01 — Authentication:** The system MUST allow an active user to sign in and sign out using an account managed by an administrator or the controlled first-admin setup process.
- **FR-02 — Role enforcement:** The system MUST distinguish Staff and Admin permissions and reject unauthorized access to administrator functions.
- **FR-03 — User administration:** An Admin MUST be able to create, edit, activate, and deactivate user accounts and assign supported roles.
- **FR-04 — Account security:** Passwords MUST be stored as password hashes, and state-changing form submissions MUST be protected against cross-site request forgery.

### Rooms and navigation

- **FR-05 — Room directory:** The system MUST organize rooms by section and floor and let authorized users view room details.
- **FR-06 — Room lookup:** Users MUST be able to locate a room by its QR code or by entering/searching for its room identifier. QR codes MUST resolve to the corresponding room in the deployed application.
- **FR-07 — Floorplans:** The application MUST display configured floorplans and allow an Admin to manage floorplan and room configuration through supported administration workflows.
- **FR-08 — Active rooms:** Rooms deactivated by an Admin MUST be excluded from active operational lists and status views while their historical records remain associated with the room.

### Checks and inspections

- **FR-09 — Check schedules:** The system MUST support condition checks in two periods per year (H1: January–June; H2: July–December) and inspections in four periods per year (Q1–Q4).
- **FR-10 — Check completion:** Staff MUST be able to complete a room check using the configured checklist, record item responses, and submit the result with the required sign-off information.
- **FR-11 — Inspection outcomes:** Inspection items MUST support Pass, Fail, and Not applicable outcomes; condition checks MUST support the configured condition rating or response options.
- **FR-12 — Check evidence:** Users MUST be able to submit a check without photos. When evidence is needed, the user MUST be able to take a photo or select an image to upload; each check supports up to four images, with a maximum accepted source size of 5 MB per image.
- **FR-13 — Draft recovery:** In-progress check data MUST be saved locally and be recoverable after navigation or a page refresh on the same browser and device.
- **FR-14 — Offline submission:** When connectivity is unavailable, supported submissions MUST be queued locally and retried when connectivity returns. A successfully submitted check MUST no longer appear as an unsent draft.
- **FR-15 — Period completion:** A room MUST count as complete for a period when a submitted check of the matching type exists within that period.

### Inventory and maintenance

- **FR-16 — Room inventory:** Staff MUST be able to record the observed quantities or presence of configured inventory items for a room. Admins MUST be able to manage inventory definitions and room assignments.
- **FR-17 — Problem reporting:** A user MUST be able to report a problem associated with a room.
- **FR-18 — Maintenance tickets:** Failed inspection items MUST be eligible to create maintenance tickets linked to their originating check. The maintenance workflow MUST expose ticket progress, including Open, In progress, and Done states.
- **FR-19 — Duplicate prevention:** Repeated failures for the same room and ticket title MUST NOT create multiple simultaneous open tickets for the same issue.

### Dashboard, reports, and administration

- **FR-20 — Dashboard:** The dashboard MUST summarize room status, scheduled work, recent reports, and active maintenance work. Users MUST be able to open room details and search for a room from the dashboard.
- **FR-21 — Work in progress:** The dashboard MUST show one in-progress local work item by default and provide an explicit way to expand the list when additional items exist.
- **FR-22 — Reports:** Authorized users MUST be able to view and filter submitted records, with server-side pagination for report pages.
- **FR-23 — Exports:** The system MUST provide the supported CSV and Excel report exports and room-detail CSV/PDF exports while protecting exported values against spreadsheet formula injection.
- **FR-24 — Check documents:** Users with permission MUST be able to view or print a report for a submitted check.
- **FR-25 — Checklist administration:** An Admin MUST be able to manage the checklist definitions used by condition checks and inspections.
- **FR-26 — Auditability:** The system MUST retain an audit log of supported key administrative and operational actions.
- **FR-27 — Language preference:** Users MUST be able to select a supported interface language; core workflows are available in English and Afrikaans, with untranslated content falling back to English.

## 6. Non-functional requirements

- **NFR-01 — Responsive use:** Core staff workflows MUST be usable on supported mobile and desktop browsers without requiring a native application.
- **NFR-02 — Transport security:** Production use MUST be served over HTTPS with secure session-cookie settings.
- **NFR-03 — Sensitive data protection:** Passwords, session data, signatures, and room evidence MUST be protected from unauthorized access. Storage buckets for check images and floorplans MUST be private; service-role credentials MUST remain server-side.
- **NFR-04 — Input validation:** Uploaded images and SVG floorplans MUST be validated. User-submitted values MUST be handled safely in rendered pages and exports.
- **NFR-05 — Data integrity:** Database constraints and application validation MUST preserve relationships among users, rooms, checks, checklist results, inventory, tickets, and evidence metadata.
- **NFR-06 — Offline resilience:** Local drafts and queued submissions MUST survive ordinary page navigation and refreshes in the same browser profile. Offline state MUST be communicated to the user, and queued work MUST be retained until it can be synchronized or the user resolves an error.
- **NFR-07 — Deployment portability:** The application MUST support its documented Supabase PostgreSQL deployment and SQL Server configuration, subject to the appropriate drivers, schema, and environment variables being installed.
- **NFR-08 — Operational health:** The deployment MUST expose liveness and readiness/health checks so the hosting platform can identify application and database availability.
- **NFR-09 — Time handling:** Period boundaries and user-facing dates MUST use the application's South African time-zone behavior consistently.
- **NFR-10 — Abuse-control limitation:** Request throttling is process-local and is not a shared cross-instance brute-force control on serverless hosting; production security MUST NOT rely on it as a distributed rate limiter.

## 7. Data and external dependencies

The application stores users and roles, sections and floors, rooms, check definitions and results, signatures, photo metadata, inventory, maintenance tickets, and audit events. The database is Supabase PostgreSQL or SQL Server according to deployment configuration. Supabase Storage is used for private floorplan and check-image objects in the documented hosted setup. The browser uses a service worker and IndexedDB for installability, locally saved drafts, and queued offline submissions.

Production behavior depends on a configured application secret, database connection, public base URL, required storage credentials and private buckets, applied schema/migrations, and a valid hosting configuration. Secrets MUST be provided through a protected environment-variable mechanism and MUST NOT be committed to the repository or included in client-side code.

## 8. Assumptions and constraints

- The organization supplies accurate room, floor, checklist, inventory, and user data and maintains administrator access.
- Each user has a supported modern browser; camera capture and installable/offline features depend on browser support and HTTPS.
- Offline drafts belong to the browser profile and device that created them; clearing browser storage can remove unsynchronized work.
- Offline submission synchronization requires the device to reconnect and the application to remain available.
- The application provides process-local request throttling only; organizations requiring distributed abuse controls must use an additional shared control at the hosting, gateway, or identity layer.
- No quantified availability, response-time, recovery-time, retention, or backup objective is defined by this document.

## 9. Acceptance criteria

The current scope is considered functionally covered when the following can be demonstrated in a configured test deployment:

1. Staff and Admin users can sign in, and Staff cannot access Admin-only pages or actions.
2. A user can locate a room through the supported room lookup and open the correct room details.
3. Staff can complete and submit a scheduled check with valid checklist responses and sign-off information, with no image required.
4. A user can attach a supported photo or take a picture within the stated count and size limits, and authorized users can access the evidence while unauthorized users cannot.
5. A saved check draft can be recovered after refresh on the same device; an offline submission is queued and no longer appears as a draft after successful synchronization.
6. A failed inspection can create a linked maintenance ticket, and the ticket can be progressed through the supported statuses without duplicate open tickets for the same issue.
7. Admins can manage the in-scope user, room, checklist, floorplan, inventory, and maintenance data.
8. The dashboard and schedule reflect submitted work for the applicable period; report filtering, pagination, and supported exports return the expected records.
9. A production deployment uses HTTPS, private storage, valid configured secrets, and functioning health/readiness endpoints.

## 10. References

- [Project README](../README.md) — feature overview, setup, database, and deployment instructions.
- [Supabase database guide](supabase-database.md) — database configuration and schema setup.
- [Check image storage guide](check-image-storage.md) — private storage, signed uploads, and offline image synchronization.