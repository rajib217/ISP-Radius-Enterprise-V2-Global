-- One-time WebAuthn first-factor ceremony bound to a restricted provisioning session.
BEGIN;
CREATE TABLE operator_mfa_provisioning_webauthn_challenges (
    id UUID PRIMARY KEY,
    session_id UUID NOT NULL REFERENCES operator_mfa_provisioning_sessions(id) ON DELETE RESTRICT,
    tenant_id UUID NOT NULL,
    user_id UUID NOT NULL REFERENCES operator_users(id) ON DELETE RESTRICT,
    challenge_hash CHAR(64) NOT NULL UNIQUE CHECK (challenge_hash ~ '^[0-9a-f]{64}$'),
    origin TEXT NOT NULL CHECK (length(origin) BETWEEN 8 AND 512),
    rp_id TEXT NOT NULL CHECK (length(rp_id) BETWEEN 1 AND 253),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ,
    failed_attempts SMALLINT NOT NULL DEFAULT 0 CHECK (failed_attempts BETWEEN 0 AND 5),
    FOREIGN KEY (tenant_id, user_id)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    CHECK (expires_at > created_at AND expires_at <= created_at + interval '5 minutes'),
    CHECK (consumed_at IS NULL OR consumed_at >= created_at)
);
CREATE INDEX operator_mfa_provisioning_webauthn_challenge_active_idx
    ON operator_mfa_provisioning_webauthn_challenges (session_id, expires_at)
    WHERE consumed_at IS NULL;
COMMIT;
