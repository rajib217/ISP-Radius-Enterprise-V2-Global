-- Record successful MFA at session issuance so password-only/legacy sessions
-- cannot be used after production enforcement is enabled.
BEGIN;
ALTER TABLE operator_sessions
    ADD COLUMN mfa_verified_at TIMESTAMPTZ;
CREATE INDEX operator_sessions_mfa_verified_idx
    ON operator_sessions (mfa_verified_at)
    WHERE revoked_at IS NULL AND mfa_verified_at IS NOT NULL;
COMMIT;
