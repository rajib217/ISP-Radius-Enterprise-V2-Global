-- Dual-control privileged first-factor enrollment and durable security alerts.
BEGIN;

ALTER TABLE operator_mfa_provisioning_invitations
    ADD COLUMN approval_required BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN approved_by_user_id UUID REFERENCES operator_users(id) ON DELETE RESTRICT,
    ADD COLUMN approved_at TIMESTAMPTZ,
    ADD CONSTRAINT operator_mfa_provisioning_approval_pair_check
        CHECK ((approved_at IS NULL) = (approved_by_user_id IS NULL)),
    ADD CONSTRAINT operator_mfa_provisioning_approval_time_check
        CHECK (approved_at IS NULL OR approved_at >= created_at),
    ADD CONSTRAINT operator_mfa_provisioning_approver_distinct_check
        CHECK (approved_by_user_id IS NULL OR (
            approved_by_user_id <> issuer_user_id
            AND approved_by_user_id <> target_user_id
        ));

CREATE TABLE operator_security_notification_outbox (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    recipient_user_id UUID NOT NULL REFERENCES operator_users(id) ON DELETE RESTRICT,
    event_type VARCHAR(80) NOT NULL CHECK (event_type IN (
        'mfa.recovery_code.redeemed',
        'mfa.factor_reset.requested',
        'mfa.factor_reset.completed',
        'mfa.privileged_provisioning.pending_approval',
        'mfa.privileged_provisioning.approved'
    )),
    dedupe_key VARCHAR(160) NOT NULL UNIQUE,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb
        CHECK (jsonb_typeof(payload) = 'object'),
    status VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'delivered', 'failed', 'dead_letter')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 20),
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    delivered_at TIMESTAMPTZ,
    last_error_code VARCHAR(80),
    CHECK ((status = 'delivered') = (delivered_at IS NOT NULL))
);
CREATE INDEX operator_security_notification_pending_idx
    ON operator_security_notification_outbox (next_attempt_at, created_at)
    WHERE status = 'pending';

COMMIT;
