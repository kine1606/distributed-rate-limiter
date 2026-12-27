CREATE TABLE IF NOT EXISTS token_platform (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    budget_nanos bigint NOT NULL DEFAULT 20000000000 CHECK (budget_nanos >= 0),
    held_nanos bigint NOT NULL DEFAULT 0 CHECK (held_nanos >= 0),
    spent_nanos bigint NOT NULL DEFAULT 0 CHECK (spent_nanos >= 0),
    paused boolean NOT NULL DEFAULT false,
    fingerprint_key_check bytea
);
INSERT INTO token_platform DEFAULT VALUES ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS token_wallets (
    workspace text PRIMARY KEY,
    daily_limit_tenths bigint NOT NULL CHECK (daily_limit_tenths >= 0),
    next_daily_limit_tenths bigint CHECK (next_daily_limit_tenths >= 0),
    next_daily_day date,
    CHECK ((next_daily_limit_tenths IS NULL) = (next_daily_day IS NULL))
);

CREATE TABLE IF NOT EXISTS token_grants (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace text NOT NULL REFERENCES token_wallets,
    reference text NOT NULL,
    granted_tenths bigint NOT NULL CHECK (granted_tenths > 0),
    held_tenths bigint NOT NULL DEFAULT 0 CHECK (held_tenths >= 0),
    spent_tenths bigint NOT NULL DEFAULT 0 CHECK (spent_tenths >= 0),
    UNIQUE (workspace, reference),
    CHECK (held_tenths <= granted_tenths - spent_tenths)
);

CREATE TABLE IF NOT EXISTS token_days (
    workspace text NOT NULL REFERENCES token_wallets,
    day date NOT NULL,
    held_tenths bigint NOT NULL DEFAULT 0 CHECK (held_tenths >= 0),
    spent_tenths bigint NOT NULL DEFAULT 0 CHECK (spent_tenths >= 0),
    limit_tenths bigint NOT NULL CHECK (limit_tenths >= 0),
    CHECK (held_tenths <= limit_tenths - spent_tenths),
    PRIMARY KEY (workspace, day)
);

CREATE TABLE IF NOT EXISTS token_requests (
    seq bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    id text PRIMARY KEY,
    workspace text NOT NULL REFERENCES token_wallets,
    idem text NOT NULL,
    fingerprint bytea NOT NULL,
    owner text NOT NULL,
    state text NOT NULL CHECK (state IN (
        'preflight', 'retryable', 'reserved', 'dispatching', 'uncertain', 'settled', 'released', 'failed'
    )),
    expires_at timestamptz,
    release_at timestamptz,
    day date,
    input_tokens integer,
    output_cap integer,
    tariff_id text,
    model text,
    settings_version text,
    reserved_tenths bigint NOT NULL DEFAULT 0 CHECK (reserved_tenths >= 0),
    supplier_hold_nanos bigint NOT NULL DEFAULT 0 CHECK (supplier_hold_nanos >= 0),
    supplier_spent_nanos bigint CHECK (supplier_spent_nanos >= 0),
    provider_request_id text,
    provider_response_id text,
    http_status integer,
    response jsonb,
    retry_after integer,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (workspace, idem),
    FOREIGN KEY (workspace, day) REFERENCES token_days (workspace, day)
);
CREATE INDEX IF NOT EXISTS token_requests_due ON token_requests (expires_at) WHERE expires_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS token_requests_usage ON token_requests (workspace, seq DESC);

CREATE TABLE IF NOT EXISTS token_allocations (
    request_id text NOT NULL REFERENCES token_requests,
    grant_id bigint NOT NULL REFERENCES token_grants,
    reserved_tenths bigint NOT NULL CHECK (reserved_tenths > 0),
    settled_tenths bigint CHECK (settled_tenths BETWEEN 0 AND reserved_tenths),
    PRIMARY KEY (request_id, grant_id)
);

CREATE TABLE IF NOT EXISTS token_events (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace text NOT NULL REFERENCES token_wallets,
    request_id text REFERENCES token_requests,
    grant_id bigint REFERENCES token_grants,
    day date,
    kind text NOT NULL,
    granted_tenths bigint NOT NULL DEFAULT 0,
    held_tenths bigint NOT NULL DEFAULT 0,
    spent_tenths bigint NOT NULL DEFAULT 0,
    supplier_held_nanos bigint NOT NULL DEFAULT 0,
    supplier_spent_nanos bigint NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
