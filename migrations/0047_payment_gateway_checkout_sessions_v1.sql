-- Durable, one-session-per-intent SSLCommerz hosted checkout creation.
BEGIN;

CREATE TABLE payment_gateway_checkout_sessions (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    payment_intent_id UUID NOT NULL,
    provider VARCHAR(64) NOT NULL CHECK (provider = 'sslcommerz'),
    gateway_account_key VARCHAR(64) NOT NULL,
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
RETURNS TRIGGER LANGUAGE plpgsql AS $
DECLARE
    intent RECORD;
BEGIN
    SELECT provider, gateway_account_key
      INTO intent
      FROM payment_intents
     WHERE tenant_id = NEW.tenant_id AND id = NEW.payment_intent_id
     FOR UPDATE;
    IF NOT FOUND
       OR intent.provider IS DISTINCT FROM NEW.provider
       OR intent.gateway_account_key IS DISTINCT FROM NEW.gateway_account_key THEN
        RAISE EXCEPTION 'Checkout session does not match its payment intent merchant binding';
    END IF;
    RETURN NEW;
END;
$;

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
