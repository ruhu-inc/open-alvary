GRANT SELECT,INSERT ON {{corpus}}.proposition, {{corpus}}.forum_assessment TO {{role_release}};
GRANT SELECT ON {{corpus}}.proposition, {{corpus}}.forum_assessment TO {{role_serving}};
GRANT SELECT ON {{corpus}}.proposition, {{corpus}}.forum_assessment TO {{role_guard}};
