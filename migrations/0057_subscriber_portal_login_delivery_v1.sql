-- Encrypted, durable OTP delivery for subscriber portal login challenges.
BEGIN;

ALTER TABLE subscriber_portal_login_challenges
    ADD COLUMN ciphertext BYTEA,
    ADD COLUMN nonce BYTEA,
    ADD COLUMN wrapped_data_key BYTEA,
    ADD COLUMN kms_key_version VARCHAR(128),
    ADD COLUMN delivery_status VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (delivery_status IN ('pending', 'processing', 'delivered', 'dead_letter')),
    ADD COLUMN delivery_attempts SMALLINT NOT NULL DEFAULT 0
        CHECK (delivery_attempts BETWEEN 0 AND 8),
    ADD COLUMN next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ADD COLUMN lease_token UUID,
    ADD COLUMN lease_expires_at TIMESTAMPTZ,
    ADD COLUMN last_error_code VARCHAR(80),
    ADD COLUMN delivered_at TIMESTAMPTZ;

ALTER TABLE subscriber_portal_login_challenges
    ADD CONSTRAINT subscriber_portal_challenge_ciphertext_check
        CHECK (ciphertext IS NULL OR octet_length(ciphertext) BETWEEN 17 AND 256),
    ADD CONSTRAINT subscriber_portal_challenge_nonce_check
        CHECK (nonce IS NULL OR octet_length(nonce) = 12),
    ADD CONSTRAINT subscriber_portal_challenge_wrapped_key_check
        CHECK (wrapped_data_key IS NULL OR octet_length(wrapped_data_key) BETWEEN 1 AND 4096),
    ADD CONSTRAINT subscriber_portal_challenge_kms_version_check
        CHECK (kms_key_version IS NULL OR length(kms_key_version) BETWEEN 1 AND 128),
    ADD CONSTRAINT subscriber_portal_challenge_delivery_payload_check
        CHECK (
            (ciphertext IS NOT NULL AND nonce IS NOT NULL
             AND wrapped_data_key IS NOT NULL AND kms_key_version IS NOT NULL)
            OR
            (ciphertext IS NULL AND nonce IS NULL
             AND wrapped_data_key IS NULL AND kms_key_version IS NULL)
        ),
    ADD CONSTRAINT subscriber_portal_challenge_lease_check
        CHECK (
            (delivery_status = 'processing')
            = (lease_token IS NOT NULL AND lease_expires_at IS NOT NULL)
        ),
    ADD CONSTRAINT subscriber_portal_challenge_delivered_check
        CHECK ((delivery_status = 'delivered') = (delivered_at IS NOT NULL));

CREATE INDEX subscriber_portal_challenge_delivery_idx
    ON subscriber_portal_login_challenges (next_attempt_at, created_at)
    WHERE status = 'pending' AND delivery_status IN ('pending', 'processing');

CREATE FUNCTION guard_subscriber_portal_login_challenge()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.subscriber_id IS DISTINCT FROM OLD.subscriber_id
       OR NEW.identity_id IS DISTINCT FROM OLD.identity_id
       OR NEW.channel IS DISTINCT FROM OLD.channel
       OR NEW.contact_version IS DISTINCT FROM OLD.contact_version
       OR NEW.code_digest IS DISTINCT FROM OLD.code_digest
       OR NEW.ciphertext IS DISTINCT FROM OLD.ciphertext
       OR NEW.nonce IS DISTINCT FROM OLD.nonce
       OR NEW.wrapped_data_key IS DISTINCT FROM OLD.wrapped_data_key
       OR NEW.kms_key_version IS DISTINCT FROM OLD.kms_key_version
       OR NEW.expires_at IS DISTINCT FROM OLD.expires_at
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'Subscriber portal challenge evidence is immutable';
    END IF;

    IF OLD.status <> 'pending' AND NEW IS DISTINCT FROM OLD THEN
        RAISE EXCEPTION 'Terminal subscriber portal challenges are immutable';
    END IF;
    IF NEW.attempts < OLD.attempts OR NEW.attempts > 5 THEN
        RAISE EXCEPTION 'Subscriber portal attempts cannot move backwards';
    END IF;
    IF OLD.delivery_status IN ('delivered', 'dead_letter')
       AND NEW.delivery_status IS DISTINCT FROM OLD.delivery_status THEN
        RAISE EXCEPTION 'Terminal subscriber portal delivery state is immutable';
    END IF;
    IF NEW.delivery_attempts < OLD.delivery_attempts OR NEW.delivery_attempts > 8 THEN
        RAISE EXCEPTION 'Subscriber portal delivery attempts cannot move backwards';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER subscriber_portal_login_challenge_guard
BEFORE UPDATE ON subscriber_portal_login_challenges
FOR EACH ROW EXECUTE FUNCTION guard_subscriber_portal_login_challenge();


-- Contact-version changes must also fence any in-flight portal delivery lease.
CREATE OR REPLACE FUNCTION invalidate_subscriber_portal_access_on_contact_change()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.contact_version IS DISTINCT FROM OLD.contact_version THEN
        UPDATE subscriber_portal_login_challenges
           SET status = 'cancelled',
               delivery_status = CASE
                   WHEN delivery_status IN ('pending', 'processing') THEN 'dead_letter'
                   ELSE delivery_status
               END,
               last_error_code = CASE
                   WHEN delivery_status IN ('pending', 'processing') THEN 'contact_changed'
                   ELSE last_error_code
               END,
               lease_token = NULL,
               lease_expires_at = NULL
         WHERE tenant_id = NEW.tenant_id
           AND subscriber_id = NEW.subscriber_id
           AND status = 'pending';

        UPDATE subscriber_portal_sessions
           SET revoked_at = now()
         WHERE tenant_id = NEW.tenant_id
           AND subscriber_id = NEW.subscriber_id
           AND revoked_at IS NULL;
    END IF;
    RETURN NEW;
END;
$$;

COMMIT;
