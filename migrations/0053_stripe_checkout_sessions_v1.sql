-- Durable, verified-contact-bound Stripe Checkout sessions.
BEGIN;

CREATE TABLE stripe_checkout_sessions (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    payment_intent_id UUID NOT NULL,
    provider VARCHAR(64) NOT NULL DEFAULT 'stripe' CHECK (provider = 'stripe'),
    gateway_account_key VARCHAR(64) NOT NULL,
    credential_version INTEGER NOT NULL
        CHECK (credential_version BETWEEN 1 AND 2147483647),
    subscriber_contact_version INTEGER NOT NULL
        CHECK (subscriber_contact_version BETWEEN 1 AND 2147483647),
    customer_data_digest CHAR(64) NOT NULL
        CHECK (customer_data_digest ~ '^[0-9a-f]{64}$'),
    status VARCHAR(16) NOT NULL
        CHECK (status IN ('creating', 'created', 'unknown', 'failed')),
    provider_session_id VARCHAR(128),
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
         AND provider_session_id IS NOT NULL
         AND provider_session_id ~ '^cs_(test|live)_[A-Za-z0-9]+$'
         AND checkout_url IS NOT NULL
         AND length(checkout_url) BETWEEN 1 AND 2048
         AND checkout_url ~ '^https://checkout\.stripe\.com/'
         AND lease_expires_at IS NULL
         AND completed_at IS NOT NULL)
        OR
        (status = 'creating'
         AND provider_session_id IS NULL
         AND checkout_url IS NULL
         AND lease_expires_at IS NOT NULL
         AND completed_at IS NULL)
        OR
        (status IN ('unknown', 'failed')
         AND provider_session_id IS NULL
         AND checkout_url IS NULL
         AND lease_expires_at IS NULL
         AND completed_at IS NOT NULL)
    )
);

CREATE UNIQUE INDEX stripe_checkout_sessions_provider_id_idx
    ON stripe_checkout_sessions (tenant_id, gateway_account_key, provider_session_id)
    WHERE provider_session_id IS NOT NULL;

CREATE INDEX stripe_checkout_sessions_status_idx
    ON stripe_checkout_sessions (status, lease_expires_at)
    WHERE status IN ('creating', 'unknown');

CREATE FUNCTION validate_stripe_checkout_session_binding()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    intent_provider VARCHAR(64);
    intent_account_key VARCHAR(64);
    intent_status VARCHAR(16);
    intent_expires_at TIMESTAMPTZ;
    intent_subscriber_id UUID;
    active_credential_version INTEGER;
    contact_version INTEGER;
    email_verified_at TIMESTAMPTZ;
    phone_verified_at TIMESTAMPTZ;
BEGIN
    SELECT intent.provider, intent.gateway_account_key, intent.status,
           intent.expires_at, intent.subscriber_id, account.active_credential_version
      INTO intent_provider, intent_account_key, intent_status,
           intent_expires_at, intent_subscriber_id, active_credential_version
      FROM payment_intents intent
      JOIN payment_gateway_accounts account
        ON account.tenant_id = intent.tenant_id
       AND account.provider = intent.provider
       AND account.account_key = intent.gateway_account_key
       AND account.status = 'active'
     WHERE intent.tenant_id = NEW.tenant_id
       AND intent.id = NEW.payment_intent_id
     FOR UPDATE OF intent, account;
    IF NOT FOUND
       OR intent_provider IS DISTINCT FROM 'stripe'
       OR intent_account_key IS DISTINCT FROM NEW.gateway_account_key
       OR active_credential_version IS DISTINCT FROM NEW.credential_version
       OR intent_status IS DISTINCT FROM 'pending'
       OR intent_expires_at <= now() THEN
        RAISE EXCEPTION 'Stripe checkout does not match a pending intent and active merchant binding';
    END IF;

    SELECT profile.contact_version, profile.email_verified_at, profile.phone_verified_at
      INTO contact_version, email_verified_at, phone_verified_at
      FROM subscriber_contact_profiles profile
     WHERE profile.tenant_id = NEW.tenant_id
       AND profile.subscriber_id = intent_subscriber_id
     FOR UPDATE;
    IF NOT FOUND
       OR contact_version IS DISTINCT FROM NEW.subscriber_contact_version
       OR email_verified_at IS NULL
       OR phone_verified_at IS NULL THEN
        RAISE EXCEPTION 'Stripe checkout requires current verified subscriber contacts';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER stripe_checkout_session_binding_guard
BEFORE INSERT ON stripe_checkout_sessions
FOR EACH ROW EXECUTE FUNCTION validate_stripe_checkout_session_binding();

CREATE FUNCTION guard_stripe_checkout_session_immutable()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Stripe checkout sessions cannot be deleted';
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
        RAISE EXCEPTION 'Stripe checkout identity is immutable';
    END IF;
    IF OLD.status IN ('created', 'unknown', 'failed')
       AND NEW IS DISTINCT FROM OLD THEN
        RAISE EXCEPTION 'Terminal Stripe checkout sessions are immutable';
    END IF;
    IF OLD.status = 'creating'
       AND NEW.status NOT IN ('creating', 'created', 'unknown', 'failed') THEN
        RAISE EXCEPTION 'Invalid Stripe checkout state transition';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER stripe_checkout_session_immutable_guard
BEFORE UPDATE OR DELETE ON stripe_checkout_sessions
FOR EACH ROW EXECUTE FUNCTION guard_stripe_checkout_session_immutable();

CREATE FUNCTION invalidate_creating_stripe_checkout_after_contact_change()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.contact_version IS DISTINCT FROM OLD.contact_version THEN
        UPDATE stripe_checkout_sessions AS checkout
           SET status = 'unknown',
               lease_expires_at = NULL,
               completed_at = now()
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

CREATE TRIGGER subscriber_contact_profiles_invalidate_stripe_checkout
AFTER UPDATE ON subscriber_contact_profiles
FOR EACH ROW EXECUTE FUNCTION invalidate_creating_stripe_checkout_after_contact_change();

COMMIT;
