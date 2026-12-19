-- A permanent bounce suppresses mail without changing the user's opt-in.
-- Journal only the transition. The provider may deliver a report more than once.
CREATE TRIGGER restrict_bounce_insert AFTER INSERT ON {{accounts}}.notification_pref
FOR EACH ROW WHEN (NEW.bounced_at IS NOT NULL)
EXECUTE FUNCTION {{policy}}.account_restriction('email.bounce','subscription_deny');
CREATE TRIGGER restrict_bounce_update AFTER UPDATE ON {{accounts}}.notification_pref
FOR EACH ROW WHEN (NEW.bounced_at IS NOT NULL AND OLD.bounced_at IS NULL)
EXECUTE FUNCTION {{policy}}.account_restriction('email.bounce','subscription_deny');
