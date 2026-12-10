# HVR Maintenance

A mobile-friendly web app for managing room checks, inspections, inventory and maintenance requests at a school hostel. Staff scan a QR code on a room door, complete a signed check on their phone (even offline), and administrators see the state of every room on a live floorplan.

## Features

**For staff**
- **QR codes per room**: scan with the in-app camera scanner, upload a photo of the code, or type the room number
- **Condition checks** (twice a year) and **inspections** (quarterly), each with a pass/fail/N/A or condition rating per item
- **Inventory counts**: confirm each expected item is present and how many there are
- **Photo evidence**: attach up to four images per check, resized and stored server-side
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
- Password hashing, login lockout after repeated failures, and a constant-time check for unknown users
- Strict SVG and image validation on uploads
- Spreadsheet formula injection protection on exports
- Security headers and secure session cookies

## Tech stack

| Layer | Technology |
|---|---|
| Backend | Python, Flask, Waitress |
| Database | PostgreSQL (Supabase) or SQL Server |
| DB layer | psycopg connection pool, with a SQL Server to PostgreSQL query translator built on `sqlglot` |
| Frontend | Jinja2 templates, vanilla JavaScript, custom CSS |
| Offline | Service worker, IndexedDB, Background Sync |
| Images and QR | Pillow, OpenCV, segno |
| Exports | openpyxl, ReportLab |

## Project structure

```
app/
├── routes/        # Blueprints: auth, dashboard, rooms, checks, admin, exports, maintenance
├── services/      # Business logic: dashboard, maintenance tickets, check images
├── templates/     # Jinja2 templates
├── static/        # CSS, JS, floorplan SVGs, service worker, manifest
├── db.py          # Connection pooling and SQL dialect translation
├── periods.py     # Check schedule rules (H1/H2, Q1-Q4)
└── compliance.py  # Which rooms are done this period
scripts/           # Setup, migration and maintenance scripts
supabase/          # PostgreSQL schema
tests/             # Unit tests
main.py            # Production entry point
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
```

### Configuration

Copy the example environment file and fill it in:

```bash
cp .env.example .env
```

| Variable | Description |
|---|---|
| `FLASK_SECRET_KEY` | A long random secret (required) |
| `DATABASE_BACKEND` | `supabase` or `mssql` |
| `SUPABASE_DB_URL` | PostgreSQL connection URI (Transaction pooler) |
| `APP_BASE_URL` | Address phones use to reach the app, so QR codes work (e.g. `http://192.168.1.50:5222`) |
| `SESSION_COOKIE_SECURE` / `BEHIND_PROXY` | Set both to `true` behind HTTPS |
| `PORT` | Defaults to `5222` |

> Never commit your `.env` file. It is already in `.gitignore`.

### Database setup

1. Run `supabase/schema.sql` in the Supabase SQL Editor.
2. Verify the connection: `python -m scripts.check_supabase`
3. Create your first admin user:
   ```bash
   python -m scripts.create_user yourname --role ADMIN --name "Your Name"
   ```
4. Sync rooms from the floorplan SVGs: `python -m scripts.sync_locations`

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

## Notes

- Check photos are stored on the app server under `instance/check-images`. Copy that folder if you move servers.
- The app can run on SQL Server or Supabase, switched with `DATABASE_BACKEND`.

## Author

**Adriaan van der Westhuizen**: Application Development graduate based in Cape Town.
Portfolio: [codera-class.github.io](https://codera-class.github.io)
