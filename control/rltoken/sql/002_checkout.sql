ALTER TABLE token_grants ADD COLUMN IF NOT EXISTS reversed_tenths bigint NOT NULL DEFAULT 0;
ALTER TABLE token_grants ADD COLUMN IF NOT EXISTS state text NOT NULL DEFAULT 'active';
DO $$ BEGIN
    ALTER TABLE token_grants ADD CONSTRAINT token_grants_reversal_check
        CHECK (reversed_tenths >= 0 AND held_tenths <= granted_tenths - spent_tenths - reversed_tenths
            AND state IN ('active','frozen','revoked'));
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

CREATE TABLE IF NOT EXISTS token_shop (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    slot_limit integer NOT NULL DEFAULT 5 CHECK (slot_limit >= 0),
    workspace_limit integer NOT NULL DEFAULT 1 CHECK (workspace_limit > 0)
);
INSERT INTO token_shop DEFAULT VALUES ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS token_packs (
    package_id text NOT NULL,
    version bigint NOT NULL CHECK (version > 0),
    credits bigint NOT NULL CHECK (credits > 0),
    amount_minor bigint NOT NULL CHECK (amount_minor > 0),
    currency text NOT NULL,
    tariff_id text NOT NULL,
    published boolean NOT NULL,
    max_purchases_per_workspace bigint CHECK (max_purchases_per_workspace > 0),
    PRIMARY KEY (package_id, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS token_packs_published ON token_packs (package_id) WHERE published;

CREATE TABLE IF NOT EXISTS token_orders (
    id text PRIMARY KEY,
    workspace text NOT NULL REFERENCES token_wallets,
    idem text NOT NULL,
    package_id text NOT NULL,
    version bigint NOT NULL,
    credits bigint NOT NULL CHECK (credits > 0),
    amount_minor bigint NOT NULL CHECK (amount_minor > 0),
    currency text NOT NULL,
    tariff_id text NOT NULL,
    checkout_type text NOT NULL DEFAULT 'self' CHECK (checkout_type = 'self'),
    state text NOT NULL DEFAULT 'open' CHECK (state IN (
        'open','pending','paid','failed','expired','disputed','refunded','review'
    )),
    payment_revision integer NOT NULL DEFAULT 0,
    grant_id bigint UNIQUE REFERENCES token_grants,
    issue text,
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (workspace, idem),
    FOREIGN KEY (package_id, version) REFERENCES token_packs (package_id, version)
);
CREATE INDEX IF NOT EXISTS token_orders_workspace ON token_orders (workspace, created_at DESC);

CREATE TABLE IF NOT EXISTS token_sandbox_payments (
    id text PRIMARY KEY,
    order_id text NOT NULL UNIQUE REFERENCES token_orders,
    status text NOT NULL CHECK (status IN ('open','pending','paid','failed','expired','disputed','refunded')),
    amount_minor bigint NOT NULL CHECK (amount_minor > 0),
    currency text NOT NULL,
    revision integer NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS token_sandbox_notices (
    id text PRIMARY KEY,
    payment_id text NOT NULL REFERENCES token_sandbox_payments,
    revision integer NOT NULL,
    received_at timestamptz,
    UNIQUE (payment_id, revision)
);

CREATE TABLE IF NOT EXISTS token_shop_sessions (
    digest text PRIMARY KEY,
    workspace text NOT NULL,
    signin_key_id text NOT NULL,
    expires_at timestamptz NOT NULL
);
