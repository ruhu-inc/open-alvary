DROP FUNCTION {{policy}}.check_admin_key(jsonb);
ALTER TABLE {{accounts}}.audit_event DROP CONSTRAINT audit_event_actor_type_check;
ALTER TABLE {{accounts}}.audit_event ADD CONSTRAINT audit_event_actor_type_check
    CHECK (actor_type IN ('person','operator','system'));
DROP TABLE {{accounts}}.admin_key;
