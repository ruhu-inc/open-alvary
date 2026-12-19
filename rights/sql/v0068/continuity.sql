-- Record denials in the authority transaction. No email, key, token or message is journaled.
ALTER TABLE {{policy}}.denial_delivery
    DROP CONSTRAINT denial_delivery_revision_key,
    DROP CONSTRAINT denial_delivery_kind_check,
    ADD CONSTRAINT denial_domain_revision UNIQUE (revision_domain, revision),
    ADD CONSTRAINT denial_kind_domain CHECK (
       (revision_domain='publication' AND kind IN ('publication_deny','erasure')) OR
       (revision_domain='account' AND kind IN ('account_deny','subscription_deny')));
CREATE TABLE {{policy}}.account_revision (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    revision bigint NOT NULL DEFAULT 0 CHECK (revision >= 0)
);
INSERT INTO {{policy}}.account_revision DEFAULT VALUES;

CREATE FUNCTION {{policy}}.account_restriction() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO 'pg_catalog', 'pg_temp'
AS $function$
DECLARE
    allocated bigint;
    target text;
    operation text := TG_ARGV[0];
    event_kind text := TG_ARGV[1];
    stamp timestamptz := statement_timestamp();
BEGIN
    IF TG_TABLE_SCHEMA <> {{accounts_literal}} THEN
        RAISE EXCEPTION 'Unexpected account restriction source';
    END IF;
    CASE TG_TABLE_NAME
        WHEN 'person' THEN
            target := OLD.id;
            IF TG_OP='UPDATE' AND NEW.state='closed' THEN
                operation := 'person.closed';
                stamp := NEW.closed_at;
            END IF;
        WHEN 'organisation' THEN
            target := OLD.id;
            IF TG_OP='UPDATE' AND NEW.state='deleted' THEN
                operation := 'organisation.deleted';
                stamp := NEW.deleted_at;
            END IF;
        WHEN 'console_session' THEN target := OLD.person_id;
        WHEN 'api_key','admin_key' THEN target := OLD.key_id;
        WHEN 'project_member' THEN target := OLD.project_id || '/' || OLD.membership_id;
        WHEN 'webhook_key' THEN target := OLD.endpoint_id || '/' || OLD.kid;
        WHEN 'notification_pref' THEN target := CASE WHEN TG_OP='INSERT' THEN NEW.person_id ELSE OLD.person_id END;
        WHEN 'watch_member' THEN
            target := CASE WHEN TG_OP='INSERT' THEN NEW.person_id || '/' || NEW.watch_id
                      ELSE OLD.person_id || '/' || OLD.watch_id END;
        ELSE target := OLD.id;
    END CASE;
    UPDATE {{policy}}.account_revision SET revision=revision+1 WHERE singleton RETURNING revision INTO STRICT allocated;
    INSERT INTO {{policy}}.denial_delivery(event_id,kind,affected,revision,revision_domain,occurred_at,erasure)
    VALUES (gen_random_uuid(),event_kind,ARRAY[operation,
      encode(sha256(convert_to(TG_TABLE_NAME || '/' || target,'UTF8')),'hex')],
      allocated,'account',stamp,TG_OP='DELETE' AND TG_TABLE_NAME='person');
    RETURN NULL;
END
$function$;
REVOKE ALL ON FUNCTION {{policy}}.account_restriction() FROM PUBLIC;
CREATE TRIGGER restrict_delete AFTER DELETE ON {{accounts}}.person FOR EACH ROW EXECUTE FUNCTION {{policy}}.account_restriction('person.restrict','account_deny');
CREATE TRIGGER restrict_update AFTER UPDATE ON {{accounts}}.person FOR EACH ROW WHEN (OLD.state IS DISTINCT FROM NEW.state AND NEW.state<>'active' OR OLD.email IS DISTINCT FROM NEW.email) EXECUTE FUNCTION {{policy}}.account_restriction('person.restrict','account_deny');
CREATE TRIGGER restrict_delete AFTER DELETE ON {{accounts}}.organisation FOR EACH ROW EXECUTE FUNCTION {{policy}}.account_restriction('organisation.restrict','account_deny');
CREATE TRIGGER restrict_update AFTER UPDATE ON {{accounts}}.organisation FOR EACH ROW WHEN (OLD.state IS DISTINCT FROM NEW.state AND NEW.state<>'active') EXECUTE FUNCTION {{policy}}.account_restriction('organisation.restrict','account_deny');
CREATE TRIGGER restrict_delete AFTER DELETE ON {{accounts}}.membership FOR EACH ROW EXECUTE FUNCTION {{policy}}.account_restriction('membership.restrict','account_deny');
CREATE TRIGGER restrict_update AFTER UPDATE ON {{accounts}}.membership FOR EACH ROW WHEN (OLD.role IS DISTINCT FROM NEW.role) EXECUTE FUNCTION {{policy}}.account_restriction('membership.restrict','account_deny');
CREATE TRIGGER restrict_delete AFTER DELETE ON {{accounts}}.project_member FOR EACH ROW EXECUTE FUNCTION {{policy}}.account_restriction('project_member.restrict','account_deny');
CREATE TRIGGER restrict_update AFTER UPDATE ON {{accounts}}.project_member FOR EACH ROW WHEN (OLD.role IS DISTINCT FROM NEW.role) EXECUTE FUNCTION {{policy}}.account_restriction('project_member.restrict','account_deny');
CREATE TRIGGER restrict_delete AFTER DELETE ON {{accounts}}.console_session FOR EACH ROW EXECUTE FUNCTION {{policy}}.account_restriction('session.end','account_deny');
CREATE TRIGGER restrict_update AFTER UPDATE ON {{accounts}}.console_session FOR EACH ROW WHEN (NEW.revoked_at IS NOT NULL AND OLD.revoked_at IS NULL) EXECUTE FUNCTION {{policy}}.account_restriction('session.end','account_deny');
CREATE TRIGGER restrict_delete AFTER DELETE ON {{accounts}}.admin_key FOR EACH ROW EXECUTE FUNCTION {{policy}}.account_restriction('admin_key.revoke','account_deny');
CREATE TRIGGER restrict_update AFTER UPDATE ON {{accounts}}.admin_key FOR EACH ROW WHEN (NEW.revoked_at IS NOT NULL AND OLD.revoked_at IS NULL) EXECUTE FUNCTION {{policy}}.account_restriction('admin_key.revoke','account_deny');
CREATE TRIGGER restrict_delete AFTER DELETE ON {{accounts}}.api_key FOR EACH ROW EXECUTE FUNCTION {{policy}}.account_restriction('api_key.revoke','account_deny');
CREATE TRIGGER restrict_update AFTER UPDATE ON {{accounts}}.api_key FOR EACH ROW WHEN (NEW.revoked_at IS NOT NULL AND OLD.revoked_at IS NULL) EXECUTE FUNCTION {{policy}}.account_restriction('api_key.revoke','account_deny');
CREATE TRIGGER restrict_delete AFTER DELETE ON {{accounts}}.client_grant FOR EACH ROW EXECUTE FUNCTION {{policy}}.account_restriction('grant.revoke','account_deny');
CREATE TRIGGER restrict_update AFTER UPDATE ON {{accounts}}.client_grant FOR EACH ROW WHEN (NEW.revoked_at IS NOT NULL AND OLD.revoked_at IS NULL) EXECUTE FUNCTION {{policy}}.account_restriction('grant.revoke','account_deny');
CREATE TRIGGER restrict_delete AFTER DELETE ON {{accounts}}.watch FOR EACH ROW EXECUTE FUNCTION {{policy}}.account_restriction('watch.delete','subscription_deny');
CREATE TRIGGER restrict_delete AFTER DELETE ON {{accounts}}.watch_member FOR EACH ROW EXECUTE FUNCTION {{policy}}.account_restriction('watch.opt_out','subscription_deny');
CREATE TRIGGER restrict_update AFTER UPDATE ON {{accounts}}.watch_member FOR EACH ROW WHEN (NEW.email='off' AND OLD.email IS DISTINCT FROM NEW.email) EXECUTE FUNCTION {{policy}}.account_restriction('watch.opt_out','subscription_deny');
CREATE TRIGGER restrict_insert AFTER INSERT ON {{accounts}}.watch_member FOR EACH ROW WHEN (NEW.email='off') EXECUTE FUNCTION {{policy}}.account_restriction('watch.opt_out','subscription_deny');
CREATE TRIGGER restrict_delete AFTER DELETE ON {{accounts}}.notification_pref FOR EACH ROW EXECUTE FUNCTION {{policy}}.account_restriction('email.opt_out','subscription_deny');
CREATE TRIGGER restrict_update AFTER UPDATE ON {{accounts}}.notification_pref FOR EACH ROW WHEN (OLD.email_on AND NOT NEW.email_on) EXECUTE FUNCTION {{policy}}.account_restriction('email.opt_out','subscription_deny');
CREATE TRIGGER restrict_insert AFTER INSERT ON {{accounts}}.notification_pref FOR EACH ROW WHEN (NOT NEW.email_on) EXECUTE FUNCTION {{policy}}.account_restriction('email.opt_out','subscription_deny');
CREATE TRIGGER restrict_delete AFTER DELETE ON {{accounts}}.webhook_key FOR EACH ROW EXECUTE FUNCTION {{policy}}.account_restriction('webhook.retire','subscription_deny');
CREATE TRIGGER restrict_update AFTER UPDATE ON {{accounts}}.webhook_key FOR EACH ROW WHEN (NEW.retires_at IS NOT NULL AND NEW.retires_at IS DISTINCT FROM OLD.retires_at) EXECUTE FUNCTION {{policy}}.account_restriction('webhook.retire','subscription_deny');
CREATE TRIGGER restrict_delete AFTER DELETE ON {{accounts}}.webhook_endpoint FOR EACH ROW EXECUTE FUNCTION {{policy}}.account_restriction('webhook.stop','subscription_deny');
CREATE TRIGGER restrict_update AFTER UPDATE ON {{accounts}}.webhook_endpoint FOR EACH ROW WHEN (NEW.state IS DISTINCT FROM OLD.state AND NEW.state<>'active' OR OLD.url IS DISTINCT FROM NEW.url) EXECUTE FUNCTION {{policy}}.account_restriction('webhook.stop','subscription_deny');
