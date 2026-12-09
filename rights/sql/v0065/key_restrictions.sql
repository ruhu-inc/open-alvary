-- Restrictions on one key (docs/architecture/projects-in-organisations-plan.md 6.5, phase 7): the classes it
-- may call (REST or MCP; NULL, every class its project and plan allow) and the client networks it may be
-- used from (up to 10 ranges; NULL, anywhere). Both are set when the key is made, never widened, and kept
-- on rotation. Connected apps sign in through the identity provider and have neither.
ALTER TABLE {{accounts}}.api_key
    ADD COLUMN classes text[] CHECK (classes IS NULL OR (cardinality(classes) BETWEEN 1 AND 2
        AND classes <@ ARRAY['rest','mcp']::text[] AND array_position(classes, NULL) IS NULL)),
    ADD COLUMN networks cidr[] CHECK (networks IS NULL OR (cardinality(networks) BETWEEN 1 AND 10
        AND array_position(networks, NULL) IS NULL));
