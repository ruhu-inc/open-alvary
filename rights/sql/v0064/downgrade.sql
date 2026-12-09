ALTER TABLE {{accounts}}.client_grant DROP CONSTRAINT client_grant_revoked_reason_check;
ALTER TABLE {{accounts}}.client_grant ADD CONSTRAINT client_grant_revoked_reason_check CHECK (revoked_reason IN
    ('person','administrator','member_left','organisation_deleted','account_closed','operator','replaced',
     'project_archived'));
ALTER TABLE {{accounts}}.api_key DROP CONSTRAINT api_key_revoked_reason_check;
ALTER TABLE {{accounts}}.api_key ADD CONSTRAINT api_key_revoked_reason_check CHECK (revoked_reason IN
    ('holder','administrator','rotated','member_left','organisation_deleted','account_closed','operator',
     'project_archived'));
DROP TRIGGER project_member_left ON {{accounts}}.project_member;
DROP TABLE {{accounts}}.project_member;
DROP FUNCTION {{policy}}.accounts_project_member_left();
ALTER TABLE {{accounts}}.membership DROP CONSTRAINT membership_in_organisation;
