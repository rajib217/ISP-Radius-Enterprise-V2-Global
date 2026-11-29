-- Controlled, one-time first-factor provisioning for operators with no active MFA.
BEGIN;

CREATE TABLE operator_mfa_provisioning_invitations (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    target_user_id UUID NOT NULL REFERENCES operator_users(id) ON DELETE RESTRICT,
    issuer_user_id UUID NOT NULL REFERENCES operator_users(id) ON DELETE RESTRICT,
    token_hash CHAR(64) NOT NULL UNIQUE
        CHECK (token_hash ~ '^[0-9a-f]{64}$'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    FOREIGN KEY (tenant_id, target_user_id)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, issuer_user_id)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    CHECK (target_user_id <> issuer_user_id),
    CHECK (expires_at > created_at AND expires_at <= created_at + interval '15 minutes'),
    CHECK (consumed_at IS NULL OR consumed_at >= created_at),
    CHECK (revoked_at IS NULL OR revoked_at >= created_at)
);
CREATE UNIQUE INDEX operator_mfa_one_pending_invitation_per_target_idx
    ON operator_mfa_provisioning_invitations (tenant_id, target_user_id)
    WHERE consumed_at IS NULL AND revoked_at IS NULL;
CREATE INDEX operator_mfa_provisioning_invitation_expiry_idx
    ON operator_mfa_provisioning_invitations (expires_at)
    WHERE consumed_at IS NULL AND revoked_at IS NULL;

-- A restricted enrollment context, not a normal operator session.
CREATE TABLE operator_mfa_provisioning_sessions (
    id UUID PRIMARY KEY,
    invitation_id UUID NOT NULL UNIQUE
        REFERENCES operator_mfa_provisioning_invitations(id) ON DELETE RESTRICT,
    tenant_id UUID NOT NULL,
    user_id UUID NOT NULL REFERENCES operator_users(id) ON DELETE RESTRICT,
    token_hash CHAR(64) NOT NULL UNIQUE
        CHECK (token_hash ~ '^[0-9a-f]{64}$'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    completed_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    FOREIGN KEY (tenant_id, user_id)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    CHECK (expires_at > created_at AND expires_at <= created_at + interval '10 minutes'),
    CHECK (completed_at IS NULL OR completed_at >= created_at),
    CHECK (revoked_at IS NULL OR revoked_at >= created_at)
);
CREATE INDEX operator_mfa_provisioning_sessions_active_idx
    ON operator_mfa_provisioning_sessions (user_id, expires_at)
    WHERE completed_at IS NULL AND revoked_at IS NULL;

COMMIT;
