GRANT SELECT,INSERT ON {{corpus}}.cohort, {{corpus}}.cohort_switch_log TO {{role_release}};
GRANT SELECT,INSERT,UPDATE ON {{corpus}}.cohort_selection TO {{role_release}};
GRANT SELECT ON {{corpus}}.cohort, {{corpus}}.cohort_selection, {{corpus}}.cohort_switch_log TO {{role_serving}};
GRANT SELECT ON {{corpus}}.cohort, {{corpus}}.cohort_selection, {{corpus}}.cohort_switch_log TO {{role_guard}};
