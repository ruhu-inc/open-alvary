-- Empty databases enrol when the first person is added. A logical copy
-- retains the old identity until fenced recovery has retired credentials.
CREATE TABLE {{policy}}.account_instance (
    singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
    system_identifier numeric NOT NULL,
    database_oid oid NOT NULL
);
INSERT INTO {{policy}}.account_instance(system_identifier,database_oid)
 SELECT system_identifier,(SELECT oid FROM pg_database WHERE datname=current_database())
 FROM pg_catalog.pg_control_system() WHERE EXISTS(SELECT FROM {{accounts}}.person);
CREATE FUNCTION {{policy}}.bind_first_account() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO 'pg_catalog', 'pg_temp'
AS $function$
BEGIN
    IF TG_TABLE_SCHEMA <> {{accounts_literal}} OR TG_TABLE_NAME <> 'person' THEN
        RAISE EXCEPTION 'Unexpected source for account binding';
    END IF;
    INSERT INTO {{policy}}.account_instance(system_identifier,database_oid)
        SELECT system_identifier,(SELECT oid FROM pg_database WHERE datname=current_database())
        FROM pg_catalog.pg_control_system() ON CONFLICT DO NOTHING;
    RETURN NEW;
END
$function$;
CREATE TRIGGER first_account AFTER INSERT ON {{accounts}}.person
FOR EACH ROW EXECUTE FUNCTION {{policy}}.bind_first_account();

CREATE FUNCTION {{policy}}.accounts_permitted() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path TO 'pg_catalog', 'pg_temp'
AS $function$
    SELECT coalesce((SELECT system_identifier = (SELECT system_identifier FROM pg_catalog.pg_control_system())
        AND database_oid = (SELECT oid FROM pg_database WHERE datname=current_database())
        FROM {{policy}}.account_instance), NOT EXISTS(SELECT FROM {{accounts}}.person))
$function$;
REVOKE ALL ON FUNCTION {{policy}}.accounts_permitted(), {{policy}}.bind_first_account() FROM PUBLIC;
REVOKE ALL ON {{policy}}.account_instance FROM PUBLIC;
