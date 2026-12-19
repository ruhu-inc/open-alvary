GRANT SELECT, INSERT ON {{policy}}.account_instance TO {{role_guard}};
GRANT EXECUTE ON FUNCTION {{policy}}.accounts_permitted() TO {{role_serving}};
