-- Tenant-isolated payment gateway account routing and immutable encrypted credential versions.
BEGIN;

CREATE TABLE payment_gateway_accounts (
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    provider VARCHAR(64) NOT NULL
        CHECK (provider ~ '^[a-z0-9][a-z0-9._-]{1,63}$'),
    account_key VARCHAR(64) NOT NULL
        CHECK (account_key ~ '^[a-z0-9][a-z0-9_-]{7,63}$'),
    active_credential_version INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'disabled')),
    created_by UUID NOT NULL,
    updated_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, provider, account_key),
    UNIQUE (provider, account_key),
    FOREIGN KEY (created_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, created_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (updated_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, updated_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    CHECK (
        (status = 'active' AND active_credential_version IS NOT NULL)
        OR status = 'disabled'
    )
);

CREATE TABLE payment_gateway_credential_versions (
    tenant_id UUID NOT NULL,
    provider VARCHAR(64) NOT NULL,
    account_key VARCHAR(64) NOT NULL,
    credential_version INTEGER NOT NULL CHECK (credential_version BETWEEN 1 AND 2147483647),
    ciphertext BYTEA NOT NULL CHECK (octet_length(ciphertext) BETWEEN 17 AND 16400),
    nonce BYTEA NOT NULL CHECK (octet_length(nonce) = 12),
    wrapped_data_key BYTEA NOT NULL
        CHECK (octet_length(wrapped_data_key) BETWEEN 1 AND 4096),
    kms_key_version VARCHAR(128) NOT NULL
        CHECK (length(kms_key_version) BETWEEN 1 AND 128),
    created_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, provider, account_key, credential_version),
    FOREIGN KEY (tenant_id, provider, account_key)
        REFERENCES payment_gateway_accounts (tenant_id, provider, account_key)
        ON DELETE RESTRICT,
    FOREIGN KEY (created_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, created_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT
);

ALTER TABLE payment_gateway_accounts
    ADD CONSTRAINT payment_gateway_accounts_active_credential_fk
    FOREIGN KEY (
        tenant_id, provider, account_key, active_credential_version
    )
    REFERENCES payment_gateway_credential_versions (
        tenant_id, provider, account_key, credential_version
    )
    ON DELETE RESTRICT;

CREATE INDEX payment_gateway_accounts_tenant_status_idx
    ON payment_gateway_accounts (tenant_id, status, provider, account_key);

CREATE FUNCTION guard_payment_gateway_credential_version_append_only()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Payment gateway credential versions are immutable';
END;
$$;

CREATE TRIGGER payment_gateway_credential_versions_append_only
BEFORE UPDATE OR DELETE ON payment_gateway_credential_versions
FOR EACH ROW EXECUTE FUNCTION guard_payment_gateway_credential_version_append_only();

CREATE FUNCTION guard_payment_gateway_account_identity()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.provider IS DISTINCT FROM OLD.provider
       OR NEW.account_key IS DISTINCT FROM OLD.account_key
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'Payment gateway account identity is immutable';
    END IF;
    IF NEW.updated_at < OLD.updated_at THEN
        RAISE EXCEPTION 'Payment gateway account update timestamp cannot move backwards';
    END IF;
    IF OLD.active_credential_version IS NOT NULL
       AND (
           NEW.active_credential_version IS NULL
           OR NEW.active_credential_version <= OLD.active_credential_version
       )
       AND NEW.active_credential_version IS DISTINCT FROM OLD.active_credential_version THEN
        RAISE EXCEPTION 'Payment gateway credential version cannot move backwards';
    END IF;
    IF OLD.status = 'disabled' AND NEW.status = 'active'
       AND COALESCE(NEW.active_credential_version, 0)
           <= COALESCE(OLD.active_credential_version, 0) THEN
        RAISE EXCEPTION 'Re-enabling a payment gateway account requires a new credential version';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER payment_gateway_accounts_identity_guard
BEFORE UPDATE ON payment_gateway_accounts
FOR EACH ROW EXECUTE FUNCTION guard_payment_gateway_account_identity();


-- Bind each intent and event receipt to the exact merchant account, not only provider.
ALTER TABLE payment_intents
    ADD COLUMN gateway_account_key VARCHAR(64);

ALTER TABLE payment_intents
    ADD CONSTRAINT payment_intents_gateway_account_fk
    FOREIGN KEY (tenant_id, provider, gateway_account_key)
    REFERENCES payment_gateway_accounts (tenant_id, provider, account_key)
    ON DELETE RESTRICT;

ALTER TABLE payment_intents
    DROP CONSTRAINT IF EXISTS payment_intents_tenant_id_provider_provider_order_reference_key;

ALTER TABLE payment_intents
    ADD CONSTRAINT payment_intents_account_order_unique
    UNIQUE (tenant_id, provider, gateway_account_key, provider_order_reference);

CREATE FUNCTION guard_payment_intent_gateway_account_immutable()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.gateway_account_key IS NULL THEN
            RAISE EXCEPTION 'New payment intents require a gateway account binding';
        END IF;
    ELSIF NEW.gateway_account_key IS DISTINCT FROM OLD.gateway_account_key THEN
        RAISE EXCEPTION 'Payment intent gateway account is immutable';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER payment_intents_gateway_account_immutable
BEFORE INSERT OR UPDATE ON payment_intents
FOR EACH ROW EXECUTE FUNCTION guard_payment_intent_gateway_account_immutable();

ALTER TABLE payment_gateway_events
    ADD COLUMN gateway_account_key VARCHAR(64);

ALTER TABLE payment_gateway_events
    DROP CONSTRAINT IF EXISTS payment_gateway_events_tenant_id_provider_provider_event_id_key;

ALTER TABLE payment_gateway_events
    ADD CONSTRAINT payment_gateway_events_account_event_unique
    UNIQUE (tenant_id, provider, gateway_account_key, provider_event_id);

ALTER TABLE payment_gateway_events
    ADD CONSTRAINT payment_gateway_events_gateway_account_fk
    FOREIGN KEY (tenant_id, provider, gateway_account_key)
    REFERENCES payment_gateway_accounts (tenant_id, provider, account_key)
    ON DELETE RESTRICT;

ALTER TABLE payment_gateway_events
    ADD CONSTRAINT payment_gateway_events_gateway_account_required
    CHECK (gateway_account_key IS NOT NULL) NOT VALID;


ALTER TABLE payments
    ADD COLUMN gateway_account_key VARCHAR(64);

ALTER TABLE payments
    DROP CONSTRAINT IF EXISTS payments_tenant_id_provider_external_transaction_id_key;

ALTER TABLE payments
    ADD CONSTRAINT payments_gateway_transaction_unique
    UNIQUE (tenant_id, provider, gateway_account_key, external_transaction_id);

ALTER TABLE payments
    ADD CONSTRAINT payments_gateway_account_fk
    FOREIGN KEY (tenant_id, provider, gateway_account_key)
    REFERENCES payment_gateway_accounts (tenant_id, provider, account_key)
    ON DELETE RESTRICT;

ALTER TABLE payments
    ADD CONSTRAINT payments_gateway_account_shape
    CHECK (
        (source_kind = 'manual' AND gateway_account_key IS NULL)
        OR (source_kind = 'gateway' AND gateway_account_key IS NOT NULL)
    ) NOT VALID;

COMMIT;
