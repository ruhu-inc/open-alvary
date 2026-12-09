-- Projects inside an organisation (docs/architecture/projects-in-organisations-plan.md, phase 3).
-- The organisation keeps the plan, the bill and the members; a project holds keys, connected apps and
-- usage. Every organisation has exactly one default project, made with it.
CREATE TABLE {{accounts}}.project (
    id text PRIMARY KEY CHECK (id ~ '^prj_[0-9A-HJKMNP-TV-Z]{26}$'),
    organisation_id text NOT NULL REFERENCES {{accounts}}.organisation (id) ON DELETE CASCADE,
    name text NOT NULL CHECK (name = btrim(name) AND char_length(name) BETWEEN 1 AND 80),
    is_default boolean NOT NULL DEFAULT false,
    state text NOT NULL DEFAULT 'active' CHECK (state IN ('active','archived')),
    -- Ceilings below the plan's allowance, and narrowing of what the plan allows (later phases).
    caps jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(caps) = 'object'),
    restrictions jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(restrictions) = 'object'),
    revision integer NOT NULL DEFAULT 1 CHECK (revision >= 1),
    -- An actor's ID, opaque like api_key.created_by, so closing that account never blocks on it.
    created_by text,
    created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    archived_at timestamptz,
    CHECK ((state = 'archived') = (archived_at IS NOT NULL)),
    -- The target of the credentials' composite keys: a credential's project is of its own organisation.
    UNIQUE (id, organisation_id)
);
CREATE UNIQUE INDEX project_default ON {{accounts}}.project (organisation_id) WHERE is_default;
CREATE UNIQUE INDEX project_active_name ON {{accounts}}.project (organisation_id, lower(name))
    WHERE state = 'active';

-- Each organisation's default project, made when it is (and below, for those that exist).
CREATE FUNCTION {{policy}}.accounts_default_project() RETURNS trigger
LANGUAGE plpgsql SET search_path TO 'pg_catalog', 'pg_temp'
AS $function$
BEGIN
    INSERT INTO {{accounts}}.project (id, organisation_id, name, is_default)
    SELECT 'prj_' || string_agg(substr('0123456789ABCDEFGHJKMNPQRSTVWXYZ', 1 + get_byte(r.b, i) % 32, 1), ''
            ORDER BY i),
        NEW.id, 'Default', true
    FROM (SELECT uuid_send(gen_random_uuid()) || uuid_send(gen_random_uuid()) AS b) r, generate_series(0, 25) i
    ON CONFLICT (organisation_id) WHERE is_default DO NOTHING;
    RETURN NULL;
END
$function$;
CREATE TRIGGER organisation_default_project AFTER INSERT ON {{accounts}}.organisation
    FOR EACH ROW EXECUTE FUNCTION {{policy}}.accounts_default_project();

-- A key or connected app made without a project lands in its organisation's default: what an image
-- older than projects writes, and what the console writes when no project is chosen.
CREATE FUNCTION {{policy}}.accounts_credential_project() RETURNS trigger
LANGUAGE plpgsql SET search_path TO 'pg_catalog', 'pg_temp'
AS $function$
BEGIN
    IF NEW.project_id IS NULL THEN
        NEW.project_id := (SELECT p.id FROM {{accounts}}.project p
            WHERE p.organisation_id = NEW.organisation_id AND p.is_default);
    END IF;
    RETURN NEW;
END
$function$;

-- Usage is counted under the credential's project; record_usage names only the credential.
CREATE FUNCTION {{policy}}.accounts_usage_project() RETURNS trigger
LANGUAGE plpgsql SET search_path TO 'pg_catalog', 'pg_temp'
AS $function$
BEGIN
    IF NEW.project_id IS NULL THEN
        NEW.project_id := coalesce(
            CASE WHEN NEW.credential LIKE 'key\_%'
                THEN (SELECT k.project_id FROM {{accounts}}.api_key k
                    WHERE k.key_id = substr(NEW.credential, 5) AND k.organisation_id = NEW.organisation_id)
                ELSE (SELECT g.project_id FROM {{accounts}}.client_grant g
                    WHERE g.id = NEW.credential AND g.organisation_id = NEW.organisation_id) END,
            (SELECT p.id FROM {{accounts}}.project p
                WHERE p.organisation_id = NEW.organisation_id AND p.is_default));
    END IF;
    RETURN NEW;
END
$function$;

REVOKE ALL ON FUNCTION {{policy}}.accounts_default_project() FROM PUBLIC;
REVOKE ALL ON FUNCTION {{policy}}.accounts_credential_project() FROM PUBLIC;
REVOKE ALL ON FUNCTION {{policy}}.accounts_usage_project() FROM PUBLIC;

-- Every organisation that exists, deleted ones included (their projects archived with them).
-- The random bytes are drawn per organisation in the inner query, so each ID is its own.
INSERT INTO {{accounts}}.project (id, organisation_id, name, is_default, state, archived_at)
SELECT (SELECT 'prj_' || string_agg(substr('0123456789ABCDEFGHJKMNPQRSTVWXYZ', 1 + get_byte(o.b, i) % 32, 1), ''
            ORDER BY i) FROM generate_series(0, 25) i),
    o.id, 'Default', true,
    CASE WHEN o.state = 'deleted' THEN 'archived' ELSE 'active' END,
    CASE WHEN o.state = 'deleted' THEN coalesce(o.deleted_at, statement_timestamp()) END
FROM (SELECT x.id, x.state, x.deleted_at, uuid_send(gen_random_uuid()) || uuid_send(gen_random_uuid()) AS b
    FROM {{accounts}}.organisation x) o;

ALTER TABLE {{accounts}}.api_key ADD COLUMN project_id text;
UPDATE {{accounts}}.api_key k SET project_id = p.id
    FROM {{accounts}}.project p WHERE p.organisation_id = k.organisation_id AND p.is_default;
ALTER TABLE {{accounts}}.api_key ALTER COLUMN project_id SET NOT NULL,
    ADD CONSTRAINT api_key_project FOREIGN KEY (project_id, organisation_id)
        REFERENCES {{accounts}}.project (id, organisation_id);
CREATE INDEX api_key_project ON {{accounts}}.api_key (project_id, created_at DESC);
CREATE TRIGGER api_key_project BEFORE INSERT ON {{accounts}}.api_key
    FOR EACH ROW EXECUTE FUNCTION {{policy}}.accounts_credential_project();

ALTER TABLE {{accounts}}.client_grant ADD COLUMN project_id text;
UPDATE {{accounts}}.client_grant g SET project_id = p.id
    FROM {{accounts}}.project p WHERE p.organisation_id = g.organisation_id AND p.is_default;
ALTER TABLE {{accounts}}.client_grant ALTER COLUMN project_id SET NOT NULL,
    ADD CONSTRAINT client_grant_project FOREIGN KEY (project_id, organisation_id)
        REFERENCES {{accounts}}.project (id, organisation_id);
CREATE INDEX client_grant_project ON {{accounts}}.client_grant (project_id, created_at DESC);
CREATE TRIGGER client_grant_project BEFORE INSERT ON {{accounts}}.client_grant
    FOR EACH ROW EXECUTE FUNCTION {{policy}}.accounts_credential_project();

-- Usage keeps its key (a credential's project never changes). A credential already purged (keys and
-- apps go a year after revocation, usage after two) is counted under its organisation's default.
ALTER TABLE {{accounts}}.usage_day ADD COLUMN project_id text;
UPDATE {{accounts}}.usage_day u SET project_id = coalesce(
    (SELECT k.project_id FROM {{accounts}}.api_key k
        WHERE u.credential LIKE 'key\_%' AND k.key_id = substr(u.credential, 5)),
    (SELECT g.project_id FROM {{accounts}}.client_grant g WHERE g.id = u.credential),
    (SELECT p.id FROM {{accounts}}.project p WHERE p.organisation_id = u.organisation_id AND p.is_default));
ALTER TABLE {{accounts}}.usage_day ALTER COLUMN project_id SET NOT NULL;
CREATE INDEX usage_day_project ON {{accounts}}.usage_day (project_id, day);
CREATE TRIGGER usage_day_project BEFORE INSERT ON {{accounts}}.usage_day
    FOR EACH ROW EXECUTE FUNCTION {{policy}}.accounts_usage_project();

-- Archiving a project ends its keys and connected apps (a later phase); the reason is allowed now.
ALTER TABLE {{accounts}}.api_key DROP CONSTRAINT api_key_revoked_reason_check;
ALTER TABLE {{accounts}}.api_key ADD CONSTRAINT api_key_revoked_reason_check CHECK (revoked_reason IN
    ('holder','administrator','rotated','member_left','organisation_deleted','account_closed','operator',
     'project_archived'));
ALTER TABLE {{accounts}}.client_grant DROP CONSTRAINT client_grant_revoked_reason_check;
ALTER TABLE {{accounts}}.client_grant ADD CONSTRAINT client_grant_revoked_reason_check CHECK (revoked_reason IN
    ('person','administrator','member_left','organisation_deleted','account_closed','operator','replaced',
     'project_archived'));
