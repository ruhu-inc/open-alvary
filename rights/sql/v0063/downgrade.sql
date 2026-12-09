DROP TRIGGER usage_day_project ON {{accounts}}.usage_day;
DROP TRIGGER client_grant_project ON {{accounts}}.client_grant;
DROP TRIGGER api_key_project ON {{accounts}}.api_key;
DROP TRIGGER organisation_default_project ON {{accounts}}.organisation;
ALTER TABLE {{accounts}}.client_grant DROP CONSTRAINT client_grant_revoked_reason_check;
ALTER TABLE {{accounts}}.client_grant ADD CONSTRAINT client_grant_revoked_reason_check CHECK (revoked_reason IN
    ('person','administrator','member_left','organisation_deleted','account_closed','operator','replaced'));
ALTER TABLE {{accounts}}.api_key DROP CONSTRAINT api_key_revoked_reason_check;
ALTER TABLE {{accounts}}.api_key ADD CONSTRAINT api_key_revoked_reason_check CHECK (revoked_reason IN
    ('holder','administrator','rotated','member_left','organisation_deleted','account_closed','operator'));
ALTER TABLE {{accounts}}.usage_day DROP COLUMN project_id;
ALTER TABLE {{accounts}}.client_grant DROP COLUMN project_id;
ALTER TABLE {{accounts}}.api_key DROP COLUMN project_id;
DROP FUNCTION {{policy}}.accounts_usage_project();
DROP FUNCTION {{policy}}.accounts_credential_project();
DROP FUNCTION {{policy}}.accounts_default_project();
DROP TABLE {{accounts}}.project;
