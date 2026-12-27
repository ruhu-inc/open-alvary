-- A monitor's pause is a restriction its owner chose. Journal it, so a restored backup taken before
-- the pause can't treat the monitor as running. Resuming never cancels an earlier entry.
CREATE TRIGGER restrict_pause AFTER UPDATE ON {{accounts}}.watch
FOR EACH ROW WHEN (NEW.state='paused' AND OLD.state IS DISTINCT FROM NEW.state)
EXECUTE FUNCTION {{policy}}.account_restriction('watch.pause','subscription_deny');
