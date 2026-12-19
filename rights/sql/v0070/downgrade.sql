DROP TRIGGER recovery_hold ON {{accounts}}.organisation;
DROP TRIGGER recovery_hold ON {{accounts}}.person;
DROP FUNCTION {{policy}}.enforce_recovery_hold();
DROP TABLE {{policy}}.account_recovery_hold;
