# Isolated teaching examples

These exercises use invented decisions, operators and users. Keep them out of
the serving and publishing paths. Their tests are useful for exploring a rule,
but cannot establish application behaviour, legal coverage, accessibility,
recovery times or release readiness.

For an application check use the real site and workbench fixtures in
`tests/dated_ui_server.py` and `tests/lineage_ui_server.py`, the browser
specs and the PostgreSQL activation, publication and account recovery tests.
Keep the public historical selector disabled pending the separate decision.
