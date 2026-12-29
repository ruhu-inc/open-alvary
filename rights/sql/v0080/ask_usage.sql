-- What each organisation's people used of the assistant (/ask) in a day: how many messages were answered and
-- what the models charged for them, in millionths of a US dollar. Never a question, an answer or a law read.
-- actor_id is opaque, as in audit_event: it outlives a deleted account and then names no one.
CREATE TABLE {{accounts}}.ask_usage_day (
    organisation_id text NOT NULL REFERENCES {{accounts}}.organisation (id) ON DELETE CASCADE,
    day date NOT NULL,
    actor_id text NOT NULL,
    messages bigint NOT NULL DEFAULT 0 CHECK (messages >= 0),
    cost_micros bigint NOT NULL DEFAULT 0 CHECK (cost_micros >= 0),
    PRIMARY KEY (organisation_id, day, actor_id)
);
CREATE INDEX ask_usage_day_day ON {{accounts}}.ask_usage_day (day);
