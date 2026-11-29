-- Lease and retry support for the operator security notification delivery worker.
BEGIN;

ALTER TABLE operator_security_notification_outbox
    DROP CONSTRAINT operator_security_notification_outbox_status_check;
ALTER TABLE operator_security_notification_outbox
    ADD CONSTRAINT operator_security_notification_outbox_status_check
        CHECK (status IN ('pending', 'processing', 'delivered', 'failed', 'dead_letter')),
    ADD COLUMN lease_token UUID,
    ADD COLUMN lease_expires_at TIMESTAMPTZ,
    ADD CONSTRAINT operator_security_notification_lease_pair_check
        CHECK ((status = 'processing') = (lease_token IS NOT NULL AND lease_expires_at IS NOT NULL));

CREATE INDEX operator_security_notification_lease_idx
    ON operator_security_notification_outbox (lease_expires_at, created_at)
    WHERE status = 'processing';

COMMIT;
