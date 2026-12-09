GRANT SELECT, UPDATE (last_used_at) ON {{accounts}}.admin_key TO {{role_guard}};
GRANT EXECUTE ON FUNCTION {{policy}}.check_admin_key(jsonb) TO {{role_serving}};
