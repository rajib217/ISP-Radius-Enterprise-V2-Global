-- Shared, privacy-preserving fixed-window API rate limits.
BEGIN;

CREATE TABLE api_rate_limits (
    key_hash CHAR(64) PRIMARY KEY CHECK (key_hash ~ '^[0-9a-f]{64}$'),
    window_started_at TIMESTAMPTZ NOT NULL,
    request_count INTEGER NOT NULL CHECK (request_count >= 1),
    expires_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (expires_at > window_started_at)
);

CREATE INDEX api_rate_limits_expiry_idx
    ON api_rate_limits (expires_at);

COMMENT ON TABLE api_rate_limits IS
    'Shared API request counters; keys are SHA-256 digests and rows expire after their fixed window.';

COMMIT;
