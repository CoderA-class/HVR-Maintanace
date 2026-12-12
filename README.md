# HVR Maintenance

A mobile-friendly web app for managing room checks, inspections, inventory and maintenance requests at a school hostel. Staff scan a QR code on a room door, complete a signed check on their phone (even offline), and administrators see the state of every room on a live floorplan.

## Features

**For staff**
- **QR codes per room**: scan with the in-app camera scanner, upload a photo of the code, or type the room number
- **Condition checks** (twice a year) and **inspections** (quarterly), each with a pass/fail/N/A or condition rating per item
- **Inventory counts**: confirm each expected item is present and how many there are
- **Photo evidence**: attach up to four resized images per check, uploaded directly to a private Supabase Storage bucket
- **Digital signatures**: drawn on a signature pad for the inspector and a second signatory or student
- **Report a problem** from any room
- **Offline support (PWA)**: drafts autosave on the device, and submissions queue in IndexedDB and sync when the connection returns
- **PDF reports** of every submitted check, with print support

**For administrators**
- **Live floorplan dashboard**: rooms are colour-coded OK, Attention, Urgent or Overdue, and clicking a room opens its details
- **Maintenance queue**: failed inspection items automatically create tickets, which move through Open, In progress and Done
- **Schedule view** showing which rooms still need their check or inspection this period
- **Reports and exports**: filterable records with CSV and Excel export, plus room details as CSV or PDF
- **Manage rooms, inventory, users and checklist items**
- **Floorplan upload**: validated SVG files add new floors and rooms
- **Audit log** of key actions

**Security**
- Role-based access (Admin and Staff)
- CSRF protection on every form
- Password hashing, per-instance request throttling, and a constant-time check for unknown users
- Strict SVG and image validation on uploads
- Spreadsheet formula injection protection on exports
- Security headers and secure session cookies

## Tech stack

| Layer | Technology |
|---|---|
| Backend | Python, Flask; Waitress for self-hosting |
| Database | PostgreSQL (Supabase) or SQL Server |
| DB layer | psycopg connection pool, with a SQL Server to PostgreSQL query translator built on `sqlglot` |
| Frontend | Jinja2 templates, vanilla JavaScript, custom CSS |
| Offline | Service worker, IndexedDB, Background Sync |
| Images and QR | Pillow, browser `BarcodeDetector`, segno |
| Exports | openpyxl, ReportLab |

## Project structure

```
app/
├── routes/        # Blueprints: auth, dashboard, rooms, checks, admin, exports, maintenance
├── services/      # Business logic: dashboard, maintenance tickets, check images
├── templates/     # Jinja2 templates
├── db.py          # Connection pooling and SQL dialect translation
├── periods.py     # Check schedule rules (H1/H2, Q1-Q4)
└── compliance.py  # Which rooms are done this period
scripts/           # Setup, migration and maintenance scripts
public/static/     # Static assets served by Vercel and Flask
public/service-worker.js
supabase/          # PostgreSQL schema
tests/             # Unit tests
main.py            # Local Waitress entry point and Vercel function
vercel.json        # Vercel function region and runtime headers
```

## Getting started

### Prerequisites
- Python 3.11+
- A PostgreSQL database (a free [Supabase](https://supabase.com) project works) or SQL Server

### Installation

```bash
git clone https://github.com/<your-username>/<repo-name>.git
cd <repo-name>
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pip install -r requirements-selfhost.txt  # needed for running main.py locally
```

### Configuration

Copy the example environment file and fill it in:

```bash
cp .env.example .env
```

| Variable | Description |
|---|---|
| `FLASK_SECRET_KEY` | A long random secret (required) |
| `ADMIN_BOOTSTRAP_TOKEN` | Optional random setup code (32+ characters) for creating the first hosted admin; remove after use |
| `DATABASE_BACKEND` | `supabase` or `mssql` |
| `SUPABASE_DB_URL` | PostgreSQL connection URI (Transaction pooler) |
| `SUPABASE_URL` | Supabase project URL used for private Storage |
| `SUPABASE_ANON_KEY` | Public project anon key used only with short-lived signed uploads |
| `SUPABASE_SERVICE_ROLE_KEY` | Server-only Storage key; never put it in browser code |
| `SUPABASE_CHECK_IMAGES_BUCKET` / `SUPABASE_FLOORPLANS_BUCKET` | Private buckets; defaults are `check-images` and `floorplans` |
| `APP_BASE_URL` | Public HTTPS URL used in QR codes (required in production) |
| `APP_ENV` | Use `production` on Vercel |
| `SESSION_COOKIE_SECURE` / `BEHIND_PROXY` | Set both to `true` on Vercel/HTTPS |
| `SUPABASE_DB_TIMEOUT` / `SUPABASE_STORAGE_TIMEOUT` | Database and Storage request timeouts in seconds |
| `PORT` | Defaults to `5222` for local/self-hosted runs |

> Never commit your `.env` file. It is already in `.gitignore`.

### Database setup

1. Run `supabase/schema.sql` in the Supabase SQL Editor.
2. Verify the connection: `python -m scripts.check_supabase`
3. Create your first admin user:
   ```bash
   python -m scripts.create_user yourname --role ADMIN --name "Your Name"
   ```
   This connects directly to the database configured in `.env`; enter the password only at the hidden prompt.
   For a hosted-only setup, add a random `ADMIN_BOOTSTRAP_TOKEN` (at least 32 characters) to the Vercel project's Production environment variables and redeploy. Open `https://<your-app-domain>/setup-admin`, enter that setup code and choose the admin username and password. The page is available only while no admin exists; after creating the account, remove `ADMIN_BOOTSTRAP_TOKEN` from Vercel and redeploy. Never share the setup code or password in chat.
   To reset an existing user's forgotten password, run:
   ```bash
   python -m scripts.reset_user_password yourname
   ```
   The reset clears failed-attempt counters and invalidates existing sessions without changing the account's role or activation status. The app does not lock accounts after repeated failed logins. Do not insert a plaintext password in SQL Editor; the app requires a Werkzeug password hash.
4. Restore the bundled floors and rooms (including the kitchen):
   `python -m scripts.restore_bundled_floorplans --dry-run`, then
   `python -m scripts.restore_bundled_floorplans`. The command only creates
   missing sections, floors, and locations; it does not restore historical checks,
   inventory, or occupant assignments. Use `scripts.sync_locations` only when
   the corresponding floor rows already exist.

More detail is in [`docs/supabase-database.md`](docs/supabase-database.md).

### Run

```bash
python main.py
```

Open `http://localhost:5222` and sign in. To install it as an app, open it on a phone and choose **Add to Home Screen**.

### Tests

```bash
python -m unittest discover tests
```

## How checks are scheduled

- **Condition checks**: twice a year (H1: Jan to Jun, H2: Jul to Dec)
- **Inspections**: four times a year (Q1 to Q4)

A room counts as done for a period once a submitted check of that type exists within it.

## Deploy to Vercel

1. In Supabase Storage, create private buckets named `check-images` and `floorplans`.
2. Apply Supabase migrations in order, including `20261212120000_active_locations_in_status.sql`; `supabase/schema.sql` includes the current view for new databases. Keep `20261211104600_production_readiness.sql` before the storage migration because storage migration updates the provider constraint.
3. Configure the environment variables above in Vercel. Use the Supabase Transaction pooler URI, set `DATABASE_BACKEND=supabase`, `APP_ENV=production`, `SESSION_COOKIE_SECURE=true`, and `BEHIND_PROXY=true`. The anon key is public; keep the service-role key server-only.
4. Before deployment, run `python -m scripts.migrate_storage_objects --dry-run` and then `python -m scripts.migrate_storage_objects` from a machine that has both the existing database and local `instance/check-images` files. The migration copies files, updates photo provider values after successful uploads, and retains the local originals for rollback.
5. Import this repository into Vercel, set region `lhr1` to stay near Supabase `eu-west-2`, and deploy. Static files are served from `public/`; `/healthz` checks database readiness.

Waitress is excluded from Vercel's runtime dependencies. The optional
`requirements-selfhost.txt` lock keeps it available for local and Docker
deployments; install `requirements-mssql.txt` as well only for SQL Server.

New check photos are resized to JPEG at or below 1920 pixels and uploaded straight to private Storage using short-lived signed upload URLs. Report image routes authorize the submitter or an administrator before issuing five-minute signed read links. The app verifies uploaded objects server-side and does not rely on the Vercel filesystem for new photos or uploaded floorplans. Keep total form metadata under Vercel's request-size limit; image bytes do not pass through the Flask function.

## Notes

- Legacy local check photos remain under `instance/check-images` until `scripts.migrate_storage_objects` copies them to Supabase Storage.
- The app can run on SQL Server or Supabase, switched with `DATABASE_BACKEND`.
- Request throttling is in-memory per application process and resets on restart; it is not shared across Vercel serverless instances. Do not treat it as a cross-instance brute-force control.

See [`docs/check-image-storage.md`](docs/check-image-storage.md) for private bucket setup and existing-file migration.
