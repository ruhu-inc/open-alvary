-- Admin keys (docs/architecture/projects-in-organisations-plan.md 6.9, phase 8). An admin key belongs to an
-- organisation, is made by an owner, manages its projects, keys, connected apps and project members through
-- the management API, and never reads the corpus: the credential gate does not know it. At most 5 work at
-- once in an organisation (the console counts), each for at most 90 days. Each has its own actor, with no
-- person, so the audit log and the keys it makes name it.
CREATE TABLE {{accounts}}.admin_key (
    key_id text PRIMARY KEY CHECK (key_id ~ '^[0-9a-f]{32}$'),
    organisation_id text NOT NULL REFERENCES {{accounts}}.organisation (id) ON DELETE CASCADE,
    actor_id text NOT NULL UNIQUE REFERENCES {{accounts}}.actor (id),
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
    secret_hash bytea NOT NULL CHECK (octet_length(secret_hash) = 32),
    last_four text NOT NULL CHECK (char_length(last_four) = 4),
    -- The owner's actor, opaque like api_key.created_by.
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    expires_at timestamptz NOT NULL,
    last_used_at timestamptz,
    revoked_at timestamptz,
    revoked_reason text CHECK (revoked_reason IN ('owner','operator','organisation_deleted')),
    revoked_by text,
    CHECK (expires_at > created_at AND expires_at <= created_at + interval '90 days'),
    CHECK ((revoked_at IS NULL) = (revoked_reason IS NULL))
);
CREATE INDEX admin_key_organisation ON {{accounts}}.admin_key (organisation_id, created_at DESC);

ALTER TABLE {{accounts}}.audit_event DROP CONSTRAINT audit_event_actor_type_check;
ALTER TABLE {{accounts}}.audit_event ADD CONSTRAINT audit_event_actor_type_check
    CHECK (actor_type IN ('person','operator','system','admin_key'));

-- The management API's check: the service never reads a key's hash. Answers the key's organisation and
-- actor, or invalid_credentials for a key that is unknown, wrong, revoked or expired, and
-- organisation_inactive for one whose organisation is suspended or deleted.
CREATE FUNCTION {{policy}}.check_admin_key(request jsonb)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO 'pg_catalog', 'pg_temp'
AS $function$
DECLARE
    now_at timestamptz := statement_timestamp();
    key_row {{accounts}}.admin_key;
    organisation_state text;
BEGIN
    IF coalesce(request->>'key_id', '') !~ '^[0-9a-f]{32}$'
        OR coalesce(request->>'secret_hash', '') !~ '^[0-9a-f]{64}$' THEN
        RETURN jsonb_build_object('ok', false, 'code', 'invalid_credentials');
    END IF;
    SELECT * INTO key_row FROM {{accounts}}.admin_key WHERE key_id = request->>'key_id';
    IF NOT FOUND OR key_row.secret_hash <> decode(request->>'secret_hash', 'hex')
        OR key_row.revoked_at IS NOT NULL OR key_row.expires_at <= now_at THEN
        RETURN jsonb_build_object('ok', false, 'code', 'invalid_credentials');
    END IF;
    SELECT state INTO organisation_state FROM {{accounts}}.organisation WHERE id = key_row.organisation_id;
    IF organisation_state IS DISTINCT FROM 'active' AND organisation_state IS DISTINCT FROM 'ownerless' THEN
        RETURN jsonb_build_object('ok', false, 'code', 'organisation_inactive');
    END IF;
    UPDATE {{accounts}}.admin_key SET last_used_at = now_at
        WHERE key_id = key_row.key_id
            AND (last_used_at IS NULL OR last_used_at < now_at - interval '1 minute');
    RETURN jsonb_build_object('ok', true, 'key_id', key_row.key_id,
        'organisation_id', key_row.organisation_id, 'actor_id', key_row.actor_id, 'name', key_row.name,
        'expires_at', key_row.expires_at);
END
$function$;
REVOKE ALL ON FUNCTION {{policy}}.check_admin_key(jsonb) FROM PUBLIC;
