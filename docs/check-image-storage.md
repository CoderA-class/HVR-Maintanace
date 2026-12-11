# Check photo files

Check and inspection photos are stored on the app server under
`instance\check-images`. SQL Server or Supabase stores the attachment metadata,
depending on the selected database backend. Supabase is not used as the image
file store.

If you move the app to a different server, copy `instance\check-images` as well
as migrating the database, or existing photo links will not find their files.
