-- Permit a non-secret security alert when an MFA provisioning invitation is revoked.
BEGIN;

ALTER TABLE operator_security_notification_outbox
    DROP CONSTRAINT operator_security_notification_outbox_event_type_check,
    ADD CONSTRAINT operator_security_notification_outbox_event_type_check
        CHECK (event_type IN (
            'mfa.recovery_code.redeemed',
            'mfa.factor_reset.requested',
            'mfa.factor_reset.completed',
            'mfa.privileged_provisioning.pending_approval',
            'mfa.privileged_provisioning.approved',
            'mfa.provisioning_invitation.revoked'
        ));

COMMIT;
