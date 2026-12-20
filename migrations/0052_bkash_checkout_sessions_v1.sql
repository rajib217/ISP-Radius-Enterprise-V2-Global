-- Tenant-bound bKash Tokenized Checkout session lifecycle.
BEGIN;

CREATE TABLE bkash_checkout_sessions (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    payment_intent_id UUID NOT NULL,
    provider VARCHAR(64) NOT NULL CHECK (provider = 'bkash'),
    gateway_account_key VARCHAR(64) NOT NULL,
    credential_version INTEGER NOT NULL CHECK (credential_version BETWEEN 1 AND 2147483647),
    subscriber_contact_version INTEGER NOT NULL
        CHECK (subscriber_contact_version BETWEEN 1 AND 2147483647),
    customer_data_digest CHAR(64) NOT NULL
        CHECK (customer_data_digest ~ '^[0-9a-f]{64}$'),
    status VARCHAR(16) NOT NULL
        CHECK (status IN ('creating', 'created', 'unknown', 'failed', 'completed')),
    provider_payment_id VARCHAR(128),
    checkout_url TEXT,
    lease_expires_at TIMESTAMPTZ,
    created_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    terminal_at TIMESTAMPTZ,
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
    FOREIGN KEY (created_by) REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, created_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    CHECK (
        (status = 'creating'
         AND provider_payment_id IS NULL AND checkout_url IS NULL
         AND lease_expires_at IS NOT NULL AND terminal_at IS NULL)
        OR
        (status = 'created'
         AND provider_payment_id IS NOT NULL AND checkout_url IS NOT NULL
         AND lease_expires_at IS NULL AND terminal_at IS NOT NULL)
        OR
        (status = 'completed'
         AND provider_payment_id IS NOT NULL AND checkout_url IS NOT NULL
         AND lease_expires_at IS NULL AND terminal_at IS NOT NULL)
        OR
        (status = 'unknown'
         AND lease_expires_at IS NULL AND terminal_at IS NOT NULL
         AND ((provider_payment_id IS NULL AND checkout_url IS NULL)
           OR (provider_payment_id IS NOT NULL AND checkout_url IS NOT NULL)))
        OR
        (status = 'failed'
         AND provider_payment_id IS NULL AND checkout_url IS NULL
         AND lease_expires_at IS NULL AND terminal_at IS NOT NULL)
    ),
    CHECK (
        checkout_url IS NULL OR
        checkout_url ~ '^https://(merchantdemo\.sandbox\.bka\.sh|payment\.sandbox\.bka\.sh|payment\.bkash\.com|payment\.pay\.bka\.sh|payment\.bka\.sh)/'
    )
);

CREATE UNIQUE INDEX bkash_checkout_provider_payment_id_idx
    ON bkash_checkout_sessions (
        tenant_id, provider, gateway_account_key, provider_payment_id
    )
    WHERE provider_payment_id IS NOT NULL;

CREATE INDEX bkash_checkout_status_idx
    ON bkash_checkout_sessions (status, lease_expires_at)
    WHERE status IN ('creating', 'unknown');

CREATE FUNCTION validate_bkash_checkout_session_binding()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    intent_provider VARCHAR(64);
    intent_account_key VARCHAR(64);
    intent_status VARCHAR(16);
    intent_expires_at TIMESTAMPTZ;
    intent_currency CHAR(3);
    intent_amount NUMERIC;
    intent_order_reference TEXT;
    intent_subscriber_id UUID;
    active_credential_version INTEGER;
    contact_version INTEGER;
    email_verified_at TIMESTAMPTZ;
    phone_verified_at TIMESTAMPTZ;
BEGIN
    SELECT intent.provider, intent.gateway_account_key, intent.status,
           intent.expires_at, intent.currency, intent.amount,
           intent.provider_order_reference, intent.subscriber_id,
           account.active_credential_version
      INTO intent_provider, intent_account_key, intent_status,
           intent_expires_at, intent_currency, intent_amount,
           intent_order_reference, intent_subscriber_id,
           active_credential_version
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
        RAISE EXCEPTION 'bKash checkout intent or active merchant account is missing';
    END IF;

    SELECT profile.contact_version, profile.email_verified_at, profile.phone_verified_at
      INTO contact_version, email_verified_at, phone_verified_at
      FROM subscriber_contact_profiles profile
     WHERE profile.tenant_id = NEW.tenant_id
       AND profile.subscriber_id = intent_subscriber_id
     FOR UPDATE;
    IF NOT FOUND
       OR contact_version IS DISTINCT FROM NEW.subscriber_contact_version
       OR email_verified_at IS NULL OR phone_verified_at IS NULL THEN
        RAISE EXCEPTION 'bKash checkout requires current verified subscriber contacts';
    END IF;

    IF intent_provider IS DISTINCT FROM 'bkash'
       OR intent_account_key IS DISTINCT FROM NEW.gateway_account_key
       OR active_credential_version IS DISTINCT FROM NEW.credential_version
       OR intent_status IS DISTINCT FROM 'pending'
       OR intent_currency IS DISTINCT FROM 'BDT'
       OR intent_amount <= 0 OR intent_amount <> round(intent_amount, 2)
       OR intent_order_reference IS NULL
       OR intent_order_reference !~ '^[A-Za-z0-9._-]{1,32} 'bKash checkout does not match its pending BDT intent and active merchant binding';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER bkash_checkout_session_binding_guard
BEFORE INSERT ON bkash_checkout_sessions
FOR EACH ROW EXECUTE FUNCTION validate_bkash_checkout_session_binding();

CREATE FUNCTION guard_bkash_checkout_session_immutable()
RETURNS TRIGGER LANGUAGE plpgsql AS $
DECLARE
    active_version INTEGER;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'bKash checkout sessions cannot be deleted';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.payment_intent_id IS DISTINCT FROM OLD.payment_intent_id
       OR NEW.provider IS DISTINCT FROM OLD.provider
       OR NEW.gateway_account_key IS DISTINCT FROM OLD.gateway_account_key
       OR NEW.credential_version IS DISTINCT FROM OLD.credential_version
       OR NEW.subscriber_contact_version IS DISTINCT FROM OLD.subscriber_contact_version
       OR NEW.customer_data_digest IS DISTINCT FROM OLD.customer_data_digest
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'bKash checkout identity is immutable';
    END IF;
    IF OLD.status IN ('failed', 'completed')
       AND NEW IS DISTINCT FROM OLD THEN
        RAISE EXCEPTION 'Terminal bKash checkout sessions are immutable';
    END IF;
    IF OLD.status = 'unknown' AND NEW IS DISTINCT FROM OLD
       AND NOT (
           NEW.status = 'completed'
           AND OLD.provider_payment_id IS NOT NULL
           AND NEW.provider_payment_id IS NOT DISTINCT FROM OLD.provider_payment_id
           AND NEW.checkout_url IS NOT DISTINCT FROM OLD.checkout_url
           AND NEW.terminal_at IS NOT DISTINCT FROM OLD.terminal_at
       ) THEN
        RAISE EXCEPTION 'Unknown bKash checkout may only complete after provider reconciliation';
    END IF;
    IF OLD.status = 'creating'
       AND NEW.status NOT IN ('creating', 'created', 'unknown', 'failed') THEN
        RAISE EXCEPTION 'Invalid bKash checkout state transition';
    END IF;
    IF OLD.status = 'created'
       AND NEW.status NOT IN ('created', 'completed') THEN
        RAISE EXCEPTION 'Invalid bKash checkout state transition';
    END IF;
    IF OLD.status = 'created' AND NEW.status = 'created'
       AND (NEW.provider_payment_id IS DISTINCT FROM OLD.provider_payment_id
         OR NEW.checkout_url IS DISTINCT FROM OLD.checkout_url
         OR NEW.lease_expires_at IS DISTINCT FROM OLD.lease_expires_at
         OR NEW.terminal_at IS DISTINCT FROM OLD.terminal_at) THEN
        RAISE EXCEPTION 'Created bKash checkout sessions are immutable';
    END IF;
    IF (OLD.status = 'creating' AND NEW.status = 'created')
       OR (OLD.status IN ('created', 'unknown') AND NEW.status = 'completed') THEN
        SELECT account.active_credential_version
          INTO active_version
          FROM payment_gateway_accounts account
         WHERE account.tenant_id = NEW.tenant_id
           AND account.provider = 'bkash'
           AND account.account_key = NEW.gateway_account_key
           AND account.status = 'active'
         FOR UPDATE;
        IF NOT FOUND OR active_version IS DISTINCT FROM NEW.credential_version THEN
            RAISE EXCEPTION 'bKash checkout cannot complete under a retired merchant credential version';
        END IF;
    END IF;
    IF OLD.status = 'created'
       AND NEW.status = 'completed'
       AND (NEW.provider_payment_id IS DISTINCT FROM OLD.provider_payment_id
         OR NEW.checkout_url IS DISTINCT FROM OLD.checkout_url
         OR NEW.terminal_at IS DISTINCT FROM OLD.terminal_at) THEN
        RAISE EXCEPTION 'bKash checkout completion cannot change provider identity';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER bkash_checkout_session_immutable_guard
BEFORE UPDATE OR DELETE ON bkash_checkout_sessions
FOR EACH ROW EXECUTE FUNCTION guard_bkash_checkout_session_immutable();

CREATE FUNCTION invalidate_bkash_checkout_after_contact_change()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.contact_version IS DISTINCT FROM OLD.contact_version THEN
        UPDATE bkash_checkout_sessions AS checkout
           SET status = 'unknown',
               lease_expires_at = NULL,
               terminal_at = now()
          FROM payment_intents AS intent
         WHERE intent.tenant_id = checkout.tenant_id
           AND intent.id = checkout.payment_intent_id
           AND intent.subscriber_id = NEW.subscriber_id
           AND checkout.tenant_id = NEW.tenant_id
           AND checkout.subscriber_contact_version = OLD.contact_version
           AND checkout.status = 'creating';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER subscriber_contact_profiles_invalidate_bkash_checkout
AFTER UPDATE ON subscriber_contact_profiles
FOR EACH ROW EXECUTE FUNCTION invalidate_bkash_checkout_after_contact_change();

COMMIT;

       OR intent_expires_at <= now() THEN
        RAISE EXCEPTION 'bKash checkout does not match its pending BDT intent and active merchant binding';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER bkash_checkout_session_binding_guard
BEFORE INSERT ON bkash_checkout_sessions
FOR EACH ROW EXECUTE FUNCTION validate_bkash_checkout_session_binding();

CREATE FUNCTION guard_bkash_checkout_session_immutable()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'bKash checkout sessions cannot be deleted';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.payment_intent_id IS DISTINCT FROM OLD.payment_intent_id
       OR NEW.provider IS DISTINCT FROM OLD.provider
       OR NEW.gateway_account_key IS DISTINCT FROM OLD.gateway_account_key
       OR NEW.credential_version IS DISTINCT FROM OLD.credential_version
       OR NEW.subscriber_contact_version IS DISTINCT FROM OLD.subscriber_contact_version
       OR NEW.customer_data_digest IS DISTINCT FROM OLD.customer_data_digest
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'bKash checkout identity is immutable';
    END IF;
    IF OLD.status IN ('failed', 'completed')
       AND NEW IS DISTINCT FROM OLD THEN
        RAISE EXCEPTION 'Terminal bKash checkout sessions are immutable';
    END IF;
    IF OLD.status = 'unknown' AND NEW IS DISTINCT FROM OLD
       AND NOT (
           NEW.status = 'completed'
           AND OLD.provider_payment_id IS NOT NULL
           AND NEW.provider_payment_id IS NOT DISTINCT FROM OLD.provider_payment_id
           AND NEW.checkout_url IS NOT DISTINCT FROM OLD.checkout_url
           AND NEW.terminal_at IS NOT DISTINCT FROM OLD.terminal_at
       ) THEN
        RAISE EXCEPTION 'Unknown bKash checkout may only complete after provider reconciliation';
    END IF;
    IF OLD.status = 'creating'
       AND NEW.status NOT IN ('creating', 'created', 'unknown', 'failed') THEN
        RAISE EXCEPTION 'Invalid bKash checkout state transition';
    END IF;
    IF OLD.status = 'created'
       AND NEW.status NOT IN ('created', 'completed') THEN
        RAISE EXCEPTION 'Invalid bKash checkout state transition';
    END IF;
    IF OLD.status = 'created' AND NEW.status = 'created'
       AND (NEW.provider_payment_id IS DISTINCT FROM OLD.provider_payment_id
         OR NEW.checkout_url IS DISTINCT FROM OLD.checkout_url
         OR NEW.lease_expires_at IS DISTINCT FROM OLD.lease_expires_at
         OR NEW.terminal_at IS DISTINCT FROM OLD.terminal_at) THEN
        RAISE EXCEPTION 'Created bKash checkout sessions are immutable';
    END IF;
    IF OLD.status = 'created'
       AND NEW.status = 'completed'
       AND (NEW.provider_payment_id IS DISTINCT FROM OLD.provider_payment_id
         OR NEW.checkout_url IS DISTINCT FROM OLD.checkout_url
         OR NEW.terminal_at IS DISTINCT FROM OLD.terminal_at) THEN
        RAISE EXCEPTION 'bKash checkout completion cannot change provider identity';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER bkash_checkout_session_immutable_guard
BEFORE UPDATE OR DELETE ON bkash_checkout_sessions
FOR EACH ROW EXECUTE FUNCTION guard_bkash_checkout_session_immutable();

CREATE FUNCTION invalidate_bkash_checkout_after_contact_change()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.contact_version IS DISTINCT FROM OLD.contact_version THEN
        UPDATE bkash_checkout_sessions AS checkout
           SET status = 'unknown',
               lease_expires_at = NULL,
               terminal_at = now()
          FROM payment_intents AS intent
         WHERE intent.tenant_id = checkout.tenant_id
           AND intent.id = checkout.payment_intent_id
           AND intent.subscriber_id = NEW.subscriber_id
           AND checkout.tenant_id = NEW.tenant_id
           AND checkout.subscriber_contact_version = OLD.contact_version
           AND checkout.status = 'creating';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER subscriber_contact_profiles_invalidate_bkash_checkout
AFTER UPDATE ON subscriber_contact_profiles
FOR EACH ROW EXECUTE FUNCTION invalidate_bkash_checkout_after_contact_change();

COMMIT;

       OR intent_expires_at <= now() THEN
        RAISE EXCEPTION 'bKash checkout does not match its pending BDT intent and active merchant binding';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER bkash_checkout_session_binding_guard
BEFORE INSERT ON bkash_checkout_sessions
FOR EACH ROW EXECUTE FUNCTION validate_bkash_checkout_session_binding();

CREATE FUNCTION guard_bkash_checkout_session_immutable()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'bKash checkout sessions cannot be deleted';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.payment_intent_id IS DISTINCT FROM OLD.payment_intent_id
       OR NEW.provider IS DISTINCT FROM OLD.provider
       OR NEW.gateway_account_key IS DISTINCT FROM OLD.gateway_account_key
       OR NEW.credential_version IS DISTINCT FROM OLD.credential_version
       OR NEW.subscriber_contact_version IS DISTINCT FROM OLD.subscriber_contact_version
       OR NEW.customer_data_digest IS DISTINCT FROM OLD.customer_data_digest
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'bKash checkout identity is immutable';
    END IF;
    IF OLD.status IN ('failed', 'completed')
       AND NEW IS DISTINCT FROM OLD THEN
        RAISE EXCEPTION 'Terminal bKash checkout sessions are immutable';
    END IF;
    IF OLD.status = 'unknown' AND NEW IS DISTINCT FROM OLD
       AND NOT (
           NEW.status = 'completed'
           AND OLD.provider_payment_id IS NOT NULL
           AND NEW.provider_payment_id IS NOT DISTINCT FROM OLD.provider_payment_id
           AND NEW.checkout_url IS NOT DISTINCT FROM OLD.checkout_url
           AND NEW.terminal_at IS NOT DISTINCT FROM OLD.terminal_at
       ) THEN
        RAISE EXCEPTION 'Unknown bKash checkout may only complete after provider reconciliation';
    END IF;
    IF OLD.status = 'creating'
       AND NEW.status NOT IN ('creating', 'created', 'unknown', 'failed') THEN
        RAISE EXCEPTION 'Invalid bKash checkout state transition';
    END IF;
    IF OLD.status = 'created'
       AND NEW.status NOT IN ('created', 'completed') THEN
        RAISE EXCEPTION 'Invalid bKash checkout state transition';
    END IF;
    IF OLD.status = 'created' AND NEW.status = 'created'
       AND (NEW.provider_payment_id IS DISTINCT FROM OLD.provider_payment_id
         OR NEW.checkout_url IS DISTINCT FROM OLD.checkout_url
         OR NEW.lease_expires_at IS DISTINCT FROM OLD.lease_expires_at
         OR NEW.terminal_at IS DISTINCT FROM OLD.terminal_at) THEN
        RAISE EXCEPTION 'Created bKash checkout sessions are immutable';
    END IF;
    IF OLD.status = 'created'
       AND NEW.status = 'completed'
       AND (NEW.provider_payment_id IS DISTINCT FROM OLD.provider_payment_id
         OR NEW.checkout_url IS DISTINCT FROM OLD.checkout_url
         OR NEW.terminal_at IS DISTINCT FROM OLD.terminal_at) THEN
        RAISE EXCEPTION 'bKash checkout completion cannot change provider identity';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER bkash_checkout_session_immutable_guard
BEFORE UPDATE OR DELETE ON bkash_checkout_sessions
FOR EACH ROW EXECUTE FUNCTION guard_bkash_checkout_session_immutable();

CREATE FUNCTION invalidate_bkash_checkout_after_contact_change()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.contact_version IS DISTINCT FROM OLD.contact_version THEN
        UPDATE bkash_checkout_sessions AS checkout
           SET status = 'unknown',
               lease_expires_at = NULL,
               terminal_at = now()
          FROM payment_intents AS intent
         WHERE intent.tenant_id = checkout.tenant_id
           AND intent.id = checkout.payment_intent_id
           AND intent.subscriber_id = NEW.subscriber_id
           AND checkout.tenant_id = NEW.tenant_id
           AND checkout.subscriber_contact_version = OLD.contact_version
           AND checkout.status = 'creating';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER subscriber_contact_profiles_invalidate_bkash_checkout
AFTER UPDATE ON subscriber_contact_profiles
FOR EACH ROW EXECUTE FUNCTION invalidate_bkash_checkout_after_contact_change();

COMMIT;

       OR intent_expires_at <= now() THEN
        RAISE EXCEPTION 'bKash checkout does not match its pending BDT intent and active merchant binding';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER bkash_checkout_session_binding_guard
BEFORE INSERT ON bkash_checkout_sessions
FOR EACH ROW EXECUTE FUNCTION validate_bkash_checkout_session_binding();

CREATE FUNCTION guard_bkash_checkout_session_immutable()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'bKash checkout sessions cannot be deleted';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.payment_intent_id IS DISTINCT FROM OLD.payment_intent_id
       OR NEW.provider IS DISTINCT FROM OLD.provider
       OR NEW.gateway_account_key IS DISTINCT FROM OLD.gateway_account_key
       OR NEW.credential_version IS DISTINCT FROM OLD.credential_version
       OR NEW.subscriber_contact_version IS DISTINCT FROM OLD.subscriber_contact_version
       OR NEW.customer_data_digest IS DISTINCT FROM OLD.customer_data_digest
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'bKash checkout identity is immutable';
    END IF;
    IF OLD.status IN ('failed', 'completed')
       AND NEW IS DISTINCT FROM OLD THEN
        RAISE EXCEPTION 'Terminal bKash checkout sessions are immutable';
    END IF;
    IF OLD.status = 'unknown' AND NEW IS DISTINCT FROM OLD
       AND NOT (
           NEW.status = 'completed'
           AND OLD.provider_payment_id IS NOT NULL
           AND NEW.provider_payment_id IS NOT DISTINCT FROM OLD.provider_payment_id
           AND NEW.checkout_url IS NOT DISTINCT FROM OLD.checkout_url
           AND NEW.terminal_at IS NOT DISTINCT FROM OLD.terminal_at
       ) THEN
        RAISE EXCEPTION 'Unknown bKash checkout may only complete after provider reconciliation';
    END IF;
    IF OLD.status = 'creating'
       AND NEW.status NOT IN ('creating', 'created', 'unknown', 'failed') THEN
        RAISE EXCEPTION 'Invalid bKash checkout state transition';
    END IF;
    IF OLD.status = 'created'
       AND NEW.status NOT IN ('created', 'completed') THEN
        RAISE EXCEPTION 'Invalid bKash checkout state transition';
    END IF;
    IF OLD.status = 'created' AND NEW.status = 'created'
       AND (NEW.provider_payment_id IS DISTINCT FROM OLD.provider_payment_id
         OR NEW.checkout_url IS DISTINCT FROM OLD.checkout_url
         OR NEW.lease_expires_at IS DISTINCT FROM OLD.lease_expires_at
         OR NEW.terminal_at IS DISTINCT FROM OLD.terminal_at) THEN
        RAISE EXCEPTION 'Created bKash checkout sessions are immutable';
    END IF;
    IF OLD.status = 'created'
       AND NEW.status = 'completed'
       AND (NEW.provider_payment_id IS DISTINCT FROM OLD.provider_payment_id
         OR NEW.checkout_url IS DISTINCT FROM OLD.checkout_url
         OR NEW.terminal_at IS DISTINCT FROM OLD.terminal_at) THEN
        RAISE EXCEPTION 'bKash checkout completion cannot change provider identity';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER bkash_checkout_session_immutable_guard
BEFORE UPDATE OR DELETE ON bkash_checkout_sessions
FOR EACH ROW EXECUTE FUNCTION guard_bkash_checkout_session_immutable();

CREATE FUNCTION invalidate_bkash_checkout_after_contact_change()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.contact_version IS DISTINCT FROM OLD.contact_version THEN
        UPDATE bkash_checkout_sessions AS checkout
           SET status = 'unknown',
               lease_expires_at = NULL,
               terminal_at = now()
          FROM payment_intents AS intent
         WHERE intent.tenant_id = checkout.tenant_id
           AND intent.id = checkout.payment_intent_id
           AND intent.subscriber_id = NEW.subscriber_id
           AND checkout.tenant_id = NEW.tenant_id
           AND checkout.subscriber_contact_version = OLD.contact_version
           AND checkout.status = 'creating';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER subscriber_contact_profiles_invalidate_bkash_checkout
AFTER UPDATE ON subscriber_contact_profiles
FOR EACH ROW EXECUTE FUNCTION invalidate_bkash_checkout_after_contact_change();

COMMIT;
