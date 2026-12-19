DROP TRIGGER first_account ON {{accounts}}.person;
DROP FUNCTION {{policy}}.accounts_permitted();
DROP FUNCTION {{policy}}.bind_first_account();
DROP TABLE {{policy}}.account_instance;
