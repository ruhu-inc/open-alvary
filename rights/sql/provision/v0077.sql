GRANT SELECT,INSERT ON {{corpus}}.component_mapping, {{corpus}}.dated_review TO {{role_release}};
GRANT SELECT,INSERT,UPDATE,DELETE ON {{corpus}}.dated_review_active TO {{role_release}};
GRANT SELECT ON {{corpus}}.component_mapping, {{corpus}}.dated_review, {{corpus}}.dated_review_active TO {{role_serving}};
GRANT SELECT ON {{corpus}}.component_mapping, {{corpus}}.dated_review, {{corpus}}.dated_review_active TO {{role_guard}};
