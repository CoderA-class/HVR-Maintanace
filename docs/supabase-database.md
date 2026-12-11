# Supabase PostgreSQL database

The app can use either its existing SQL Server database or Supabase PostgreSQL.
SQL Server remains the default. Set `DATABASE_BACKEND=supabase` to switch the
app's query layer to Supabase; the query adapter translates the existing
SQL Server statements for PostgreSQL.

## Get the connection string

1. Open the Supabase project and choose **Connect**.
2. Select the **Transaction pooler** connection method for this Flask app.
3. Copy the PostgreSQL URI and replace its password placeholder with the
   project's database password. Find or reset that password under
   **Project Settings → Database**. Use the database password, not an API key.
   The URI should include `sslmode=require`; URL-encode special characters in
   the password if you enter it manually.

The URI contains a database password. Keep it private and do not paste it in
chat, commit it, or put it in browser JavaScript.

## Configure this app

Add these lines to the existing project-root `.env`:

```env
DATABASE_BACKEND=supabase
SUPABASE_DB_URL=postgresql://postgres.project-ref:password@pooler-host:6543/postgres?sslmode=require
```

Replace the sample URI with the one from Supabase. Do not overwrite `.env` with
`.env.example`; the example is only a template. To switch back to SQL Server,
set `DATABASE_BACKEND=mssql`. The existing `MSSQL_*` settings remain available.

## Create the database schema

In the Supabase dashboard, open **SQL Editor**, paste the contents of
`supabase/schema.sql`, and run it once. It creates the `dbo` schema, application
tables, indexes, constraints, and the dashboard status view.

To copy the existing SQL Server data, first back up the source database and
pause app writes. The Supabase schema must be empty. With both the existing
`MSSQL_*` settings and `SUPABASE_DB_URL` configured, run from the project root:

```powershell
.\.venv\Scripts\python.exe -m scripts.migrate_mssql_data_to_supabase
```

The copy runs in one Supabase transaction, preserves existing identity values,
and refuses to run if any destination table already contains rows. It copies
database records, not files from `instance\check-images`; copy that directory
separately if existing local photos must move to another server.

After creating the schema and, if needed, copying data, restart the app. Do not
set `DATABASE_BACKEND=supabase` until the schema exists and the connection URI
has been saved. The app cannot connect to your Supabase project until you add
that URI locally.
