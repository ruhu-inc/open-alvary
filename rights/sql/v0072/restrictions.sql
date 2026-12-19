-- Policy changes can narrow access without revoking a key. Journal changes
-- conservatively. A later grant never cancels an earlier recovery restriction.
CREATE TRIGGER restrict_scope_update AFTER UPDATE ON {{accounts}}.project
FOR EACH ROW WHEN (NEW.state='archived' AND OLD.state<>'archived' OR OLD.restrictions IS DISTINCT FROM NEW.restrictions OR OLD.caps IS DISTINCT FROM NEW.caps)
EXECUTE FUNCTION {{policy}}.account_restriction('project.restrict','account_deny');
CREATE TRIGGER restrict_scope_delete AFTER DELETE ON {{accounts}}.project
FOR EACH ROW
EXECUTE FUNCTION {{policy}}.account_restriction('project.restrict','account_deny');
CREATE TRIGGER restrict_scope_update AFTER UPDATE ON {{accounts}}.api_key
FOR EACH ROW WHEN (OLD.revoked_at IS NULL AND NEW.revoked_at IS NULL AND (OLD.classes IS DISTINCT FROM NEW.classes OR OLD.networks IS DISTINCT FROM NEW.networks OR NEW.expires_at < OLD.expires_at OR OLD.project_id IS DISTINCT FROM NEW.project_id))
EXECUTE FUNCTION {{policy}}.account_restriction('api_key.restrict','account_deny');
CREATE TRIGGER restrict_scope_update AFTER UPDATE ON {{accounts}}.invitation
FOR EACH ROW WHEN (OLD.state='pending' AND (NEW.state<>'pending' OR NEW.expires_at < OLD.expires_at OR OLD.role IS DISTINCT FROM NEW.role))
EXECUTE FUNCTION {{policy}}.account_restriction('invitation.restrict','account_deny');
CREATE TRIGGER restrict_scope_delete AFTER DELETE ON {{accounts}}.invitation
FOR EACH ROW WHEN (OLD.state='pending')
EXECUTE FUNCTION {{policy}}.account_restriction('invitation.restrict','account_deny');
CREATE TRIGGER restrict_scope_update AFTER UPDATE ON {{accounts}}.entitlement
FOR EACH ROW WHEN (OLD.tier_id IS DISTINCT FROM NEW.tier_id OR OLD.scope IS DISTINCT FROM NEW.scope OR NEW.starts_at > OLD.starts_at OR (NEW.ends_at IS NOT NULL AND (OLD.ends_at IS NULL OR NEW.ends_at < OLD.ends_at)) OR (OLD.state IS DISTINCT FROM NEW.state AND NEW.state<>'active'))
EXECUTE FUNCTION {{policy}}.account_restriction('entitlement.restrict','account_deny');
CREATE TRIGGER restrict_scope_delete AFTER DELETE ON {{accounts}}.entitlement
FOR EACH ROW
EXECUTE FUNCTION {{policy}}.account_restriction('entitlement.restrict','account_deny');
