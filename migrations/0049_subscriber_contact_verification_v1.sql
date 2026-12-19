-- Durable one-time email/phone verification challenges and delivery leases.
BEGIN;

CREATE TABLE subscriber_contact_verification_challenges (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    subscriber_id UUID NOT NULL,
    channel VARCHAR(8) NOT NULL CHECK (channel IN ('email', 'phone')),
    contact_version INTEGER NOT NULL CHECK (contact_version BETWEEN 1 AND 2147483647),
    code_digest CHAR(64) NOT NULL CHECK (code_digest ~ '^[0-9a-f]{64}$'),
    ciphertext BYTEA NOT NULL CHECK (octet_length(ciphertext) BETWEEN 17 AND 256),
    nonce BYTEA NOT NULL CHECK (octet_length(nonce) = 12),
    wrapped_data_key BYTEA NOT NULL CHECK (octet_length(wrapped_data_key) BETWEEN 1 AND 4096),
    kms_key_version VARCHAR(128) NOT NULL CHECK (length(kms_key_version) BETWEEN 1 AND 128),
    status VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'consumed', 'locked', 'expired', 'cancelled')),
    attempts SMALLINT NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 5),
    expires_at TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ,
    delivery_status VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (delivery_status IN ('pending', 'processing', 'delivered', 'dead_letter')),
    delivery_attempts SMALLINT NOT NULL DEFAULT 0 CHECK (delivery_attempts BETWEEN 0 AND 8),
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    lease_token UUID,
    lease_expires_at TIMESTAMPTZ,
    last_error_code VARCHAR(80),
    delivered_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, subscriber_id)
        REFERENCES subscriber_contact_profiles (tenant_id, subscriber_id) ON DELETE RESTRICT,
    CHECK (expires_at > created_at),
    CHECK ((status = 'consumed') = (consumed_at IS NOT NULL)),
    CHECK ((delivery_status = 'delivered') = (delivered_at IS NOT NULL)),
    CHECK (
        (delivery_status = 'processing')
        = (lease_token IS NOT NULL AND lease_expires_at IS NOT NULL)
    )
);

CREATE UNIQUE INDEX subscriber_contact_verification_one_pending_idx
    ON subscriber_contact_verification_challenges (tenant_id, subscriber_id, channel)
    WHERE status = 'pending';

CREATE INDEX subscriber_contact_verification_delivery_idx
    ON subscriber_contact_verification_challenges (next_attempt_at, created_at)
    WHERE status = 'pending' AND delivery_status IN ('pending', 'processing');

CREATE INDEX subscriber_contact_verification_tenant_idx
    ON subscriber_contact_verification_challenges (tenant_id, subscriber_id, created_at DESC);

CREATE FUNCTION guard_subscriber_contact_verification_challenge()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.subscriber_id IS DISTINCT FROM OLD.subscriber_id
       OR NEW.channel IS DISTINCT FROM OLD.channel
       OR NEW.contact_version IS DISTINCT FROM OLD.contact_version
       OR NEW.code_digest IS DISTINCT FROM OLD.code_digest
       OR NEW.ciphertext IS DISTINCT FROM OLD.ciphertext
       OR NEW.nonce IS DISTINCT FROM OLD.nonce
       OR NEW.wrapped_data_key IS DISTINCT FROM OLD.wrapped_data_key
       OR NEW.kms_key_version IS DISTINCT FROM OLD.kms_key_version
       OR NEW.expires_at IS DISTINCT FROM OLD.expires_at
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'Subscriber contact verification challenge evidence is immutable';
    END IF;

    IF OLD.status <> 'pending' AND NEW IS DISTINCT FROM OLD THEN
        RAISE EXCEPTION 'Terminal subscriber contact verification challenges are immutable';
    END IF;
    IF OLD.status = 'pending' AND NEW.status NOT IN (
        'pending', 'consumed', 'locked', 'expired', 'cancelled'
    ) THEN
        RAISE EXCEPTION 'Invalid subscriber contact verification challenge transition';
    END IF;
    IF NEW.attempts < OLD.attempts OR NEW.attempts > 5 THEN
        RAISE EXCEPTION 'Subscriber contact verification attempts cannot move backwards';
    END IF;
    IF OLD.delivery_status IN ('delivered', 'dead_letter')
       AND NEW.delivery_status IS DISTINCT FROM OLD.delivery_status THEN
        RAISE EXCEPTION 'Terminal subscriber contact delivery state is immutable';
    END IF;
    IF NEW.delivery_attempts < OLD.delivery_attempts OR NEW.delivery_attempts > 8 THEN
        RAISE EXCEPTION 'Subscriber contact delivery attempts cannot move backwards';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER subscriber_contact_verification_challenge_guard
BEFORE UPDATE ON subscriber_contact_verification_challenges
FOR EACH ROW EXECUTE FUNCTION guard_subscriber_contact_verification_challenge();

CREATE FUNCTION cancel_stale_subscriber_contact_challenges()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.ciphertext IS DISTINCT FROM OLD.ciphertext
       OR NEW.nonce IS DISTINCT FROM OLD.nonce
       OR NEW.wrapped_data_key IS DISTINCT FROM OLD.wrapped_data_key
       OR NEW.kms_key_version IS DISTINCT FROM OLD.kms_key_version THEN
        UPDATE subscriber_contact_verification_challenges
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
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER subscriber_contact_profiles_cancel_verification
AFTER UPDATE ON subscriber_contact_profiles
FOR EACH ROW EXECUTE FUNCTION cancel_stale_subscriber_contact_challenges();

COMMIT;
