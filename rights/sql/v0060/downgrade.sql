DROP FUNCTION {{policy}}.site_ticket_key(bytea);
DROP FUNCTION {{policy}}.record_report(jsonb);
DROP TABLE {{accounts}}.site_ticket_key;
DROP TABLE {{accounts}}.reader_report;
ALTER TABLE {{accounts}}.person DROP COLUMN works_in;
ALTER TABLE {{accounts}}.person DROP COLUMN describes;
