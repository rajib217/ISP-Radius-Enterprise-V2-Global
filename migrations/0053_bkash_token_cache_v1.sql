-- Encrypted bKash access/refresh token cache with a distributed refresh lease.
BEGIN;

CREATE TABLE bkash_token_cache (
    tenant_id UUID NOT NULL,
    provider VARCHAR(64) NOT NULL DEFAULT 'bkash' CHECK (provider = 'bkash'),
    gateway_account_key VARCHAR(64) NOT NULL,
    credential_version INTEGER NOT NULL CHECK (credential_version BETWEEN 1 AND 2147483647),
    ciphertext BYTEA,
    nonce BYTEA,
    wrapped_data_key BYTEA,
    kms_key_version VARCHAR(128),
    access_expires_at TIMESTAMPTZ,
    refresh_expires_at TIMESTAMPTZ,
    lease_id UUID,
    lease_expires_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, gateway_account_key, credential_version),
    FOREIGN KEY (tenant_id, provider, gateway_account_key)
        REFERENCES payment_gateway_accounts (tenant_id, provider, account_key)
        ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, provider, gateway_account_key, credential_version)
        REFERENCES payment_gateway_credential_versions (
            tenant_id, provider, account_key, credential_version
        ) ON DELETE RESTRICT,
    CHECK (
        (ciphertext IS NULL AND nonce IS NULL AND wrapped_data_key IS NULL
         AND kms_key_version IS NULL AND access_expires_at IS NULL
         AND refresh_expires_at IS NULL)
        OR
        (ciphertext IS NOT NULL AND octet_length(ciphertext) BETWEEN 1 AND 16384
         AND nonce IS NOT NULL AND octet_length(nonce) = 12
         AND wrapped_data_key IS NOT NULL AND octet_length(wrapped_data_key) BETWEEN 1 AND 4096
         AND kms_key_version IS NOT NULL AND length(kms_key_version) BETWEEN 1 AND 128
         AND access_expires_at IS NOT NULL AND refresh_expires_at IS NOT NULL
         AND refresh_expires_at > access_expires_at)
    ),
    CHECK ((lease_id IS NULL AND lease_expires_at IS NULL)
        OR (lease_id IS NOT NULL AND lease_expires_at IS NOT NULL))
);

CREATE INDEX bkash_token_cache_lease_expiry_idx
    ON bkash_token_cache (lease_expires_at)
    WHERE lease_id IS NOT NULL;

CREATE FUNCTION guard_bkash_token_cache_identity()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'bKash token cache rows cannot be deleted';
    END IF;
    IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.provider IS DISTINCT FROM OLD.provider
       OR NEW.gateway_account_key IS DISTINCT FROM OLD.gateway_account_key
       OR NEW.credential_version IS DISTINCT FROM OLD.credential_version THEN
        RAISE EXCEPTION 'bKash token cache identity is immutable';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER bkash_token_cache_identity_guard
BEFORE UPDATE OR DELETE ON bkash_token_cache
FOR EACH ROW EXECUTE FUNCTION guard_bkash_token_cache_identity();

COMMIT;
