-- Only recovery writes this table. Ordinary suspension and restoration are separate.
CREATE TABLE {{policy}}.account_recovery_hold (
    subject bytea PRIMARY KEY CHECK(octet_length(subject)=32)
);
REVOKE ALL ON {{policy}}.account_recovery_hold FROM PUBLIC;
CREATE FUNCTION {{policy}}.enforce_recovery_hold() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO 'pg_catalog', 'pg_temp'
AS $function$
BEGIN
    IF TG_TABLE_SCHEMA <> {{accounts_literal}} OR TG_TABLE_NAME NOT IN ('person','organisation') THEN
        RAISE EXCEPTION 'Unexpected source for account recovery check';
    END IF;
    IF NEW.state IN ('active','ownerless') AND EXISTS (
        SELECT FROM {{policy}}.account_recovery_hold
        WHERE subject=sha256(convert_to(TG_TABLE_NAME || '/' || NEW.id,'UTF8'))
    ) THEN
        RAISE EXCEPTION 'Reconcile account restrictions before reopening' USING ERRCODE='OA701';
    END IF;
    RETURN NEW;
END
$function$;
REVOKE ALL ON FUNCTION {{policy}}.enforce_recovery_hold() FROM PUBLIC;
CREATE TRIGGER recovery_hold BEFORE INSERT OR UPDATE OF state, id ON {{accounts}}.person
FOR EACH ROW EXECUTE FUNCTION {{policy}}.enforce_recovery_hold();
CREATE TRIGGER recovery_hold BEFORE INSERT OR UPDATE OF state, id ON {{accounts}}.organisation
FOR EACH ROW EXECUTE FUNCTION {{policy}}.enforce_recovery_hold();
