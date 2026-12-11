# Private Storage for check photos and floorplans

Create two **private** Supabase Storage buckets: `check-images` and `floorplans`.
Configure `SUPABASE_URL`, `SUPABASE_ANON_KEY`, and `SUPABASE_SERVICE_ROLE_KEY`, and
keep the matching bucket variables at their defaults unless the bucket names
change. Never add the service-role key to JavaScript, HTML, or public build
variables. The anon key is public and is returned only with short-lived signed
upload URLs; the service-role key remains on the server.

New check images are resized in the browser to JPEG at a maximum edge of 1920
pixels, uploaded directly to `check-images` using a short-lived signed upload URL,
and checked again by the server before their metadata is attached to a submitted
check. Offline submissions keep image blobs in the user's IndexedDB outbox and
upload them when synchronization resumes. Image report routes check the user's
permission before redirecting to a five-minute signed read link.

Uploaded floorplans use `<svg_key>.svg` objects in the `floorplans` bucket. The
authenticated `/floorplans/<svg_key>.svg` route fetches and caches each object;
the service worker retains floorplans that have already been opened for offline
viewing.

For an existing deployment, first apply
`supabase/migrations/20261211140600_supabase_storage.sql` in Supabase SQL Editor
(or run `python -m scripts.migrate_supabase_storage` for SQL Server). Then, from
a machine with the current database, the local photo files, and Supabase
credentials configured, run:

```powershell
python -m scripts.migrate_storage_objects --dry-run
python -m scripts.migrate_storage_objects
```

The script copies local photo objects using their existing storage paths and
updates `storage_provider` to `supabase` only after each upload succeeds. It
copies existing floorplan files under their existing database keys. Local
originals are intentionally retained until you verify the deployed reports and
floorplans; remove them only under your normal retention and backup policy.
