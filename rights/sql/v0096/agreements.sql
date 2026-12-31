-- Each agreement to buy a plan: who agreed, for whom, to which price and terms, in which words. Kept while the
-- plan runs and six years after (accounts.privacy purge), so past the audit log's two years.
CREATE TABLE {{accounts}}.billing_agreement (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    at timestamptz NOT NULL DEFAULT statement_timestamp(),
    organisation_id text NOT NULL,
    organisation_name text NOT NULL,
    person_id text NOT NULL,
    email text NOT NULL,
    tier_id text NOT NULL,
    billing_interval text NOT NULL CHECK (billing_interval IN ('month', 'year')),
    collection_method text NOT NULL CHECK (collection_method IN ('charge_automatically', 'send_invoice')),
    amount bigint,
    currency text,
    terms_version text NOT NULL,
    plan_terms_version text NOT NULL,
    statement text NOT NULL
);
CREATE INDEX billing_agreement_organisation ON {{accounts}}.billing_agreement (organisation_id, at);
CREATE INDEX billing_agreement_person ON {{accounts}}.billing_agreement (person_id, at);
