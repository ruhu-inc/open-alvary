-- No prompts, answers or user identifiers. A short lease covers a crashed worker.
CREATE TABLE {{accounts}}.ask_pending (
    id uuid PRIMARY KEY,
    organisation_id text NOT NULL REFERENCES {{accounts}}.organisation (id) ON DELETE CASCADE,
    day date NOT NULL,
    expires_at timestamptz NOT NULL DEFAULT (now() + interval '10 minutes')
);
-- Model work on failed or refused answers counts only towards the service limit.
CREATE TABLE {{accounts}}.ask_failed_day (
    day date PRIMARY KEY,
    cost_micros bigint NOT NULL CHECK (cost_micros >= 0)
);
