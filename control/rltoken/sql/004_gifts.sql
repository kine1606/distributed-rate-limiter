ALTER TABLE token_shop ADD COLUMN IF NOT EXISTS gifts_enabled boolean NOT NULL DEFAULT false;

-- A paid gift order is the claimable entitlement. Claiming sets claimed_by and grant_id together.
ALTER TABLE token_orders DROP CONSTRAINT IF EXISTS token_orders_checkout_type_check;
ALTER TABLE token_orders ADD COLUMN IF NOT EXISTS gift_digest text;
ALTER TABLE token_orders ADD COLUMN IF NOT EXISTS claimed_by text REFERENCES token_wallets;
DO $$ BEGIN
    ALTER TABLE token_orders ADD CONSTRAINT token_orders_gift_check CHECK (
        (checkout_type = 'self' AND gift_digest IS NULL AND claimed_by IS NULL)
        OR (checkout_type = 'gift' AND (claimed_by IS NULL) = (grant_id IS NULL)));
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS token_orders_gift_digest ON token_orders (gift_digest);

CREATE TABLE IF NOT EXISTS token_order_events (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id text NOT NULL REFERENCES token_orders,
    kind text NOT NULL,
    actor text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
