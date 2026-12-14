-- Deleting a key (owner, 2026-12-14: "delete api key like in Google AI Studio, revoke before delete"). A
-- deleted key leaves the console's lists. Its row stays, revoked, so the audit log, the usage it made and a
-- rotated key's predecessor still name it, and the credential check refuses it as it refuses any revoked key.
ALTER TABLE {{accounts}}.api_key
    ADD COLUMN deleted_at timestamptz,
    ADD CONSTRAINT api_key_deleted_is_revoked CHECK (deleted_at IS NULL OR revoked_at IS NOT NULL);
ALTER TABLE {{accounts}}.admin_key
    ADD COLUMN deleted_at timestamptz,
    ADD CONSTRAINT admin_key_deleted_is_revoked CHECK (deleted_at IS NULL OR revoked_at IS NOT NULL);
