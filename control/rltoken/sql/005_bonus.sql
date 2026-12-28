-- The terms of a campaign never change. token_shop.campaign is the one on offer now, NULL for none.
CREATE TABLE IF NOT EXISTS token_campaigns (
    id text PRIMARY KEY,
    package_id text NOT NULL,
    bonus_credits bigint NOT NULL CHECK (bonus_credits > 0),
    max_remaining_credits bigint NOT NULL CHECK (max_remaining_credits >= 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE token_shop ADD COLUMN IF NOT EXISTS campaign text REFERENCES token_campaigns;

-- When a workspace first saw the offer, and what it owned then.
CREATE TABLE IF NOT EXISTS token_campaign_views (
    campaign text NOT NULL REFERENCES token_campaigns,
    workspace text NOT NULL REFERENCES token_wallets,
    remaining_tenths bigint NOT NULL,
    shown_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (campaign, workspace)
);

-- The offer saved on a qualifying order. UNIQUE (workspace, reference) on token_grants allows one bonus per campaign.
ALTER TABLE token_orders ADD COLUMN IF NOT EXISTS campaign text REFERENCES token_campaigns;
ALTER TABLE token_orders ADD COLUMN IF NOT EXISTS bonus_credits bigint NOT NULL DEFAULT 0;
ALTER TABLE token_orders ADD COLUMN IF NOT EXISTS remaining_tenths_at_quote bigint;
ALTER TABLE token_orders ADD COLUMN IF NOT EXISTS bonus_grant_id bigint UNIQUE REFERENCES token_grants;
DO $$ BEGIN
    ALTER TABLE token_orders ADD CONSTRAINT token_orders_bonus_check CHECK (
        (campaign IS NULL AND bonus_credits = 0 AND remaining_tenths_at_quote IS NULL AND bonus_grant_id IS NULL)
        OR (campaign IS NOT NULL AND bonus_credits > 0 AND remaining_tenths_at_quote IS NOT NULL
            AND checkout_type = 'self'));
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;
