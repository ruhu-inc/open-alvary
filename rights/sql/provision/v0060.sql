GRANT SELECT,INSERT,UPDATE,DELETE ON {{accounts}}.reader_report, {{accounts}}.site_ticket_key TO {{role_guard}};
GRANT EXECUTE ON FUNCTION {{policy}}.record_report(jsonb) TO {{role_serving}};
GRANT EXECUTE ON FUNCTION {{policy}}.site_ticket_key(bytea) TO {{role_serving}};
