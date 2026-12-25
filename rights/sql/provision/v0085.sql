GRANT SELECT,INSERT,UPDATE,DELETE ON {{changes}}.reference_state TO {{role_release}};
GRANT SELECT ON {{changes}}.reference_state TO {{role_serving}};
