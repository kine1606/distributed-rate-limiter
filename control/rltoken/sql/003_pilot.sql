ALTER TABLE token_shop ADD COLUMN IF NOT EXISTS sales_paused boolean NOT NULL DEFAULT false;
