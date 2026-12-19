-- Durable, one-session-per-intent SSLCommerz hosted checkout creation.
BEGIN;

CREATE TABLE payment_gateway_checkout_sessions (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    payment_intent_id UUID NOT NULL,
    provider VARCHAR(64) NOT NULL CHECK (provider = 'sslcommerz'),
    gateway_account_key VARCHAR(64) NOT NULL,
    credential_version INTEGER NOT NULL
        CHECK (credential_version BETWEEN 1 AND 2147483647),
    status VARCHAR(16) NOT NULL
        CHECK (status IN ('creating', 'created', 'unknown', 'failed')),
    customer_data_digest CHAR(64) NOT NULL
        CHECK (customer_data_digest ~ '^[0-9a-f]{64}$'),
    provider_session_key VARCHAR(128),
    checkout_url TEXT,
    lease_expires_at TIMESTAMPTZ,
    created_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, payment_intent_id),
    FOREIGN KEY (tenant_id, payment_intent_id)
        REFERENCES payment_intents (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, provider, gateway_account_key)
        REFERENCES payment_gateway_accounts (tenant_id, provider, account_key)
        ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, provider, gateway_account_key, credential_version)
        REFERENCES payment_gateway_credential_versions (
            tenant_id, provider, account_key, credential_version
        ) ON DELETE RESTRICT,
    FOREIGN KEY (created_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, created_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    CHECK (
        (status = 'created'
         AND provider_session_key IS NOT NULL
         AND length(provider_session_key) BETWEEN 1 AND 128
         AND checkout_url IS NOT NULL
         AND length(checkout_url) BETWEEN 1 AND 255
         AND checkout_url ~ '^https://(sandbox|securepay)\.sslcommerz\.com/'
         AND lease_expires_at IS NULL
         AND completed_at IS NOT NULL)
        OR
        (status = 'creating'
         AND provider_session_key IS NULL
         AND checkout_url IS NULL
         AND lease_expires_at IS NOT NULL
         AND completed_at IS NULL)
        OR
        (status IN ('unknown', 'failed')
         AND provider_session_key IS NULL
         AND checkout_url IS NULL
         AND lease_expires_at IS NULL
         AND completed_at IS NOT NULL)
    )
);

CREATE UNIQUE INDEX payment_gateway_checkout_sessions_provider_key_idx
    ON payment_gateway_checkout_sessions (
        tenant_id, provider, gateway_account_key, provider_session_key
    )
    WHERE provider_session_key IS NOT NULL;

CREATE FUNCTION validate_payment_gateway_checkout_session_binding()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    intent_provider VARCHAR(64);
    intent_account_key VARCHAR(64);
    intent_status VARCHAR(16);
    intent_expires_at TIMESTAMPTZ;
    active_credential_version INTEGER;
BEGIN
    SELECT intent.provider, intent.gateway_account_key, intent.status,
           intent.expires_at, account.active_credential_version
      INTO intent_provider, intent_account_key, intent_status,
           intent_expires_at, active_credential_version
      FROM payment_intents intent
      JOIN payment_gateway_accounts account
        ON account.tenant_id = intent.tenant_id
       AND account.provider = intent.provider
       AND account.account_key = intent.gateway_account_key
       AND account.status = 'active'
     WHERE intent.tenant_id = NEW.tenant_id
       AND intent.id = NEW.payment_intent_id
     FOR UPDATE OF intent, account;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Checkout session payment intent or active merchant account is missing';
    END IF;
    IF intent_provider IS DISTINCT FROM NEW.provider
       OR intent_account_key IS DISTINCT FROM NEW.gateway_account_key
       OR active_credential_version IS DISTINCT FROM NEW.credential_version
       OR intent_status IS DISTINCT FROM 'pending'
       OR intent_expires_at <= now() THEN
        RAISE EXCEPTION 'Checkout session does not match its pending intent and active merchant binding';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER payment_gateway_checkout_session_binding_guard
BEFORE INSERT ON payment_gateway_checkout_sessions
FOR EACH ROW EXECUTE FUNCTION validate_payment_gateway_checkout_session_binding();

CREATE INDEX payment_gateway_checkout_sessions_status_idx
    ON payment_gateway_checkout_sessions (status, lease_expires_at)
    WHERE status IN ('creating', 'unknown');

CREATE FUNCTION guard_payment_gateway_checkout_session_immutable()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Payment gateway checkout sessions cannot be deleted';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.payment_intent_id IS DISTINCT FROM OLD.payment_intent_id
       OR NEW.provider IS DISTINCT FROM OLD.provider
       OR NEW.gateway_account_key IS DISTINCT FROM OLD.gateway_account_key
       OR NEW.credential_version IS DISTINCT FROM OLD.credential_version
       OR NEW.customer_data_digest IS DISTINCT FROM OLD.customer_data_digest
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'Payment gateway checkout identity is immutable';
    END IF;
    IF OLD.status IN ('created', 'unknown', 'failed')
       AND NEW IS DISTINCT FROM OLD THEN
        RAISE EXCEPTION 'Terminal payment gateway checkout sessions are immutable';
    END IF;
    IF OLD.status = 'creating' AND NEW.status NOT IN ('creating', 'created', 'unknown', 'failed') THEN
        RAISE EXCEPTION 'Invalid payment gateway checkout state transition';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER payment_gateway_checkout_session_guard
BEFORE UPDATE OR DELETE ON payment_gateway_checkout_sessions
FOR EACH ROW EXECUTE FUNCTION guard_payment_gateway_checkout_session_immutable();

COMMIT;
