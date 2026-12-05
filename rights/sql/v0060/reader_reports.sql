-- Reader reports and who a console account says it is (owner, 2026-12-05;
-- docs/architecture/usefulness-and-describes-you-proposal.md).
--
-- A reader may point at a problem with a public record: the whole record, a part of its text (a provision's
-- anchor) or words in it. Nothing public changes because of a report; it puts an item in front of a reviewer.
-- A report holds no address and nothing typed: the words must be in the published text (checked by the
-- website before it is written here), and the network is a keyed one-way code that changes every day and is
-- cleared the next day. Closed reports are deleted 90 days after closing.

-- What best describes a console account's person, and the country they mainly work in: optional, each
-- reported only as totals (accounts.traffic), never sent elsewhere, and deleted with the account.
ALTER TABLE {{accounts}}.person ADD COLUMN describes text CHECK (describes IN ('legal_aid', 'lawyer',
    'business', 'government', 'journalist_civil_society', 'researcher', 'student', 'developer', 'other',
    'prefer_not_to_say'));
ALTER TABLE {{accounts}}.person ADD COLUMN works_in text CHECK (works_in ~ '^([a-z]{2}|prefer_not_to_say)$');

CREATE TABLE {{accounts}}.reader_report (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    received_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    day date NOT NULL DEFAULT (statement_timestamp() AT TIME ZONE 'UTC')::date,
    source_id text NOT NULL CHECK (source_id ~ '^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,159}$'),
    -- The text the reader had open; none for a report on a record without a public text.
    text_id text CHECK (text_id ~ '^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,159}$'),
    language text CHECK (language ~ '^[a-z]{2,3}([_-][A-Za-z0-9]{2,8})?$'),
    scope text NOT NULL CHECK (scope IN ('record', 'part', 'quote')),
    -- A provision's anchor on the record page; none when the reader was not sure where.
    anchor text CHECK (anchor ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$'),
    -- Words of the published text, as the website found them in it.
    quote text CHECK (char_length(quote) BETWEEN 1 AND 300),
    reason text NOT NULL CHECK (reason IN ('text_missing', 'different_law', 'status_wrong', 'details_wrong',
        'words_wrong', 'missing_here', 'layout_broken')),
    -- The public record a reader chose as the law that changed this one (status reports only).
    changed_by text CHECK (changed_by ~ '^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,159}$'),
    -- The day's keyed one-way code of the reader's network: limits repeats, cleared the next day.
    network bytea CHECK (octet_length(network) = 16),
    -- Kept after the code is cleared: which report this was from its network on this record that day (a
    -- record's networks are its reports with 1 here; 5 means that network reached the record's limit), and
    -- whether it was that network's first report of the day.
    nth_on_record smallint NOT NULL DEFAULT 1 CHECK (nth_on_record BETWEEN 1 AND 5),
    first_today boolean NOT NULL DEFAULT true,
    state text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'fixed', 'nothing_wrong', 'spam')),
    closed_by text CHECK (char_length(closed_by) BETWEEN 1 AND 320),
    closed_at timestamptz,
    CHECK ((scope = 'record') = (reason IN ('text_missing', 'different_law', 'status_wrong', 'details_wrong'))),
    CHECK (scope <> 'record' OR (anchor IS NULL AND quote IS NULL)),
    CHECK (scope <> 'quote' OR quote IS NOT NULL),
    CHECK (scope = 'quote' OR quote IS NULL),
    CHECK (changed_by IS NULL OR reason = 'status_wrong'),
    CHECK (scope = 'record' OR text_id IS NOT NULL),
    CHECK ((state = 'open') = (closed_at IS NULL) AND (closed_at IS NULL) = (closed_by IS NULL))
);
CREATE INDEX reader_report_open ON {{accounts}}.reader_report (source_id) WHERE state = 'open';
CREATE INDEX reader_report_day ON {{accounts}}.reader_report (day, network);
CREATE INDEX reader_report_closed ON {{accounts}}.reader_report (closed_at) WHERE closed_at IS NOT NULL;

-- The key the website signs its short-lived page tickets with: one, made on first use, never rotated here.
CREATE TABLE {{accounts}}.site_ticket_key (
    id boolean PRIMARY KEY DEFAULT true CHECK (id),
    key bytea NOT NULL CHECK (octet_length(key) = 32),
    created_at timestamptz NOT NULL DEFAULT statement_timestamp()
);

-- One report, written if the limits allow it. Returns what happened: taken, or taken_first when it is the
-- network's first report of the day; repeat (the same spot and reason
-- from the same network today), over_limit (5 reports on one record or 10 in all from one network
-- today) or capped (1,000 reports today from everyone). Run by the website's login; it can neither read the
-- reports nor change one.
CREATE FUNCTION {{policy}}.record_report(report jsonb) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO 'pg_catalog', 'pg_temp'
AS $function$
DECLARE
    today date := (statement_timestamp() AT TIME ZONE 'UTC')::date;
    code bytea := decode(report->>'network', 'hex');
    spot text := concat_ws(chr(31), report->>'scope', report->>'language', report->>'anchor', report->>'quote');
    on_record integer := 0;
    in_all integer := 0;
BEGIN
    -- Yesterday's network codes go, and closed reports 90 days after closing, whenever a report comes in;
    -- the daily privacy purge does the same for days with none.
    UPDATE {{accounts}}.reader_report SET network = NULL WHERE day < today AND network IS NOT NULL;
    DELETE FROM {{accounts}}.reader_report WHERE closed_at < statement_timestamp() - interval '90 days';

    -- One network at a time, so two reports sent together cannot both pass its limits.
    PERFORM pg_advisory_xact_lock(hashtextextended('reader_report:' || coalesce(report->>'network', ''), 0));
    IF (SELECT count(*) FROM {{accounts}}.reader_report WHERE day = today) >= 1000 THEN
        RETURN 'capped';
    END IF;
    IF code IS NOT NULL THEN
        IF EXISTS (
            SELECT 1 FROM {{accounts}}.reader_report AS r
            WHERE r.day = today AND r.network = code AND r.source_id = report->>'source_id'
                AND r.reason = report->>'reason'
                AND concat_ws(chr(31), r.scope, r.language, r.anchor, r.quote) = spot
        ) THEN
            RETURN 'repeat';
        END IF;
        SELECT count(*) FILTER (WHERE r.source_id = report->>'source_id'), count(*) INTO on_record, in_all
        FROM {{accounts}}.reader_report AS r WHERE r.day = today AND r.network = code;
        IF on_record >= 5 OR in_all >= 10 THEN
            RETURN 'over_limit';
        END IF;
    END IF;
    INSERT INTO {{accounts}}.reader_report
        (source_id, text_id, language, scope, anchor, quote, reason, changed_by, network, nth_on_record, first_today)
    VALUES (report->>'source_id', report->>'text_id', report->>'language', report->>'scope', report->>'anchor',
        report->>'quote', report->>'reason', report->>'changed_by', code, on_record + 1, in_all = 0);
    RETURN CASE WHEN in_all = 0 THEN 'taken_first' ELSE 'taken' END;
END
$function$;

-- The ticket key, made from the caller's candidate the first time it is asked for.
CREATE FUNCTION {{policy}}.site_ticket_key(candidate bytea) RETURNS bytea
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO 'pg_catalog', 'pg_temp'
AS $function$
DECLARE
    found bytea;
BEGIN
    INSERT INTO {{accounts}}.site_ticket_key (key) VALUES (candidate) ON CONFLICT (id) DO NOTHING;
    SELECT k.key INTO found FROM {{accounts}}.site_ticket_key AS k;
    RETURN found;
END
$function$;

REVOKE ALL ON FUNCTION {{policy}}.record_report(jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION {{policy}}.site_ticket_key(bytea) FROM PUBLIC;
