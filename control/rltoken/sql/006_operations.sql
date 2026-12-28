CREATE INDEX IF NOT EXISTS token_requests_refused ON token_requests (created_at) WHERE state = 'retryable';
