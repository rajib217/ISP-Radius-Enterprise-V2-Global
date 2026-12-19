-- Tenant-scoped subscriber contact profiles protected with KMS envelope encryption.
BEGIN;

CREATE TABLE subscriber_contact_profiles (
    tenant_id UUID NOT NULL,
    subscriber_id UUID NOT NULL,
    contact_version INTEGER NOT NULL CHECK (contact_version BETWEEN 1 AND 2147483647),
    ciphertext BYTEA NOT NULL CHECK (octet_length(ciphertext) BETWEEN 17 AND 16384),
    nonce BYTEA NOT NULL CHECK (octet_length(nonce) = 12),
    wrapped_data_key BYTEA NOT NULL CHECK (octet_length(wrapped_data_key) BETWEEN 1 AND 4096),
    kms_key_version VARCHAR(128) NOT NULL CHECK (length(kms_key_version) BETWEEN 1 AND 128),
    email_verified_at TIMESTAMPTZ,
    phone_verified_at TIMESTAMPTZ,
    created_by UUID NOT NULL,
    updated_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, subscriber_id),
    FOREIGN KEY (tenant_id, subscriber_id)
        REFERENCES subscribers (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (created_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, created_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (updated_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, updated_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT
);

CREATE INDEX subscriber_contact_profiles_tenant_updated_idx
    ON subscriber_contact_profiles (tenant_id, updated_at DESC);

CREATE FUNCTION guard_subscriber_contact_profile_mutation()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.email_verified_at IS NOT NULL OR NEW.phone_verified_at IS NOT NULL THEN
            RAISE EXCEPTION 'Subscriber contact verification requires a verification challenge';
        END IF;
        RETURN NEW;
    END IF;

    IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.subscriber_id IS DISTINCT FROM OLD.subscriber_id
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'Subscriber contact profile identity is immutable';
    END IF;

    IF NEW.ciphertext IS DISTINCT FROM OLD.ciphertext
       OR NEW.nonce IS DISTINCT FROM OLD.nonce
       OR NEW.wrapped_data_key IS DISTINCT FROM OLD.wrapped_data_key
       OR NEW.kms_key_version IS DISTINCT FROM OLD.kms_key_version THEN
        IF NEW.contact_version <> OLD.contact_version + 1 THEN
            RAISE EXCEPTION 'Subscriber contact profile version must increase exactly once';
        END IF;
        NEW.email_verified_at := NULL;
        NEW.phone_verified_at := NULL;
    ELSIF NEW.contact_version <> OLD.contact_version THEN
        RAISE EXCEPTION 'Subscriber contact version cannot change without new encrypted data';
    END IF;

    IF (
        (NEW.email_verified_at IS DISTINCT FROM OLD.email_verified_at
         AND NEW.email_verified_at IS NOT NULL)
        OR
        (NEW.phone_verified_at IS DISTINCT FROM OLD.phone_verified_at
         AND NEW.phone_verified_at IS NOT NULL)
    ) AND current_setting('isp_radius.contact_verification', true) IS DISTINCT FROM 'verified' THEN
        RAISE EXCEPTION 'Subscriber contact verification requires a verification challenge';
    END IF;

    IF NEW.updated_at < OLD.updated_at THEN
        RAISE EXCEPTION 'Subscriber contact profile timestamp cannot move backwards';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER subscriber_contact_profiles_mutation_guard
BEFORE INSERT OR UPDATE ON subscriber_contact_profiles
FOR EACH ROW EXECUTE FUNCTION guard_subscriber_contact_profile_mutation();

COMMIT;
