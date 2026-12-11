ALTER TABLE dbo.check_images
    DROP CONSTRAINT IF EXISTS check_images_storage_provider_check;
ALTER TABLE dbo.check_images
    DROP CONSTRAINT IF EXISTS ck_check_images_provider;
ALTER TABLE dbo.check_images
    DROP CONSTRAINT IF EXISTS ck_check_images_provider_v2;
ALTER TABLE dbo.check_images
    ADD CONSTRAINT ck_check_images_provider_v2
    CHECK (storage_provider IN ('local', 'supabase'));