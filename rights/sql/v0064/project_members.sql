-- Project members and roles (docs/architecture/projects-in-organisations-plan.md, phase 5). A person's
-- role in a project: owners and admins of the organisation are its admins in every project, without
-- being added; in the default project every member has the role matching their organisation role; in
-- any other project, the role they were added with, or none.
ALTER TABLE {{accounts}}.membership ADD CONSTRAINT membership_in_organisation UNIQUE (id, organisation_id);

CREATE TABLE {{accounts}}.project_member (
    project_id text NOT NULL,
    organisation_id text NOT NULL,
    membership_id text NOT NULL,
    role text NOT NULL CHECK (role IN ('project_admin','developer','viewer')),
    -- An actor's ID, opaque like api_key.created_by.
    added_by text,
    added_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (project_id, membership_id),
    -- The project and the membership are of the same organisation.
    FOREIGN KEY (project_id, organisation_id) REFERENCES {{accounts}}.project (id, organisation_id)
        ON DELETE CASCADE,
    FOREIGN KEY (membership_id, organisation_id) REFERENCES {{accounts}}.membership (id, organisation_id)
        ON DELETE CASCADE
);
CREATE INDEX project_member_membership ON {{accounts}}.project_member (membership_id);

-- Leaving a project, or becoming its viewer, revokes the person's own keys and connected apps in it, as
-- leaving the organisation does. Owners and admins of the organisation keep them (they are admins of every
-- project), and a membership already gone was handled as 'member_left'.
CREATE FUNCTION {{policy}}.accounts_project_member_left() RETURNS trigger
LANGUAGE plpgsql SET search_path TO 'pg_catalog', 'pg_temp'
AS $function$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.role IN ('project_admin','developer') THEN
        RETURN NULL;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM {{accounts}}.membership m
            WHERE m.id = OLD.membership_id AND m.role IN ('developer','viewer')) THEN
        RETURN NULL;
    END IF;
    UPDATE {{accounts}}.api_key SET revoked_at = statement_timestamp(), revoked_reason = 'removed_from_project'
        WHERE holder_membership = OLD.membership_id AND project_id = OLD.project_id AND revoked_at IS NULL;
    UPDATE {{accounts}}.client_grant SET revoked_at = statement_timestamp(), revoked_reason = 'removed_from_project'
        WHERE membership_id = OLD.membership_id AND project_id = OLD.project_id AND revoked_at IS NULL;
    RETURN NULL;
END
$function$;
REVOKE ALL ON FUNCTION {{policy}}.accounts_project_member_left() FROM PUBLIC;
CREATE TRIGGER project_member_left AFTER DELETE OR UPDATE OF role ON {{accounts}}.project_member
    FOR EACH ROW EXECUTE FUNCTION {{policy}}.accounts_project_member_left();

ALTER TABLE {{accounts}}.api_key DROP CONSTRAINT api_key_revoked_reason_check;
ALTER TABLE {{accounts}}.api_key ADD CONSTRAINT api_key_revoked_reason_check CHECK (revoked_reason IN
    ('holder','administrator','rotated','member_left','organisation_deleted','account_closed','operator',
     'project_archived','removed_from_project'));
ALTER TABLE {{accounts}}.client_grant DROP CONSTRAINT client_grant_revoked_reason_check;
ALTER TABLE {{accounts}}.client_grant ADD CONSTRAINT client_grant_revoked_reason_check CHECK (revoked_reason IN
    ('person','administrator','member_left','organisation_deleted','account_closed','operator','replaced',
     'project_archived','removed_from_project'));
