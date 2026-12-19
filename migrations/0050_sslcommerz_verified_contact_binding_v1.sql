-- Bind SSLCommerz hosted checkout sessions to verified subscriber contact versions.
BEGIN;

ALTER TABLE payment_gateway_checkout_sessions
    ADD COLUMN subscriber_contact_version INTEGER
        CHECK (subscriber_contact_version BETWEEN 1 AND 2147483647);

-- A pre-migration creation lease cannot prove which verified subscriber contact
-- version was sent to the provider. Treat it as uncertain and reconcile it.
UPDATE payment_gateway_checkout_sessions
   SET status = 'unknown',
       lease_expires_at = NULL,
       completed_at = now()
 WHERE status = 'creating';

CREATE OR REPLACE FUNCTION validate_payment_gateway_checkout_session_binding()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    intent_provider VARCHAR(64);
    intent_account_key VARCHAR(64);
    intent_status VARCHAR(16);
    intent_expires_at TIMESTAMPTZ;
    intent_subscriber_id UUID;
    active_credential_version INTEGER;
    contact_version INTEGER;
    contact_email_verified_at TIMESTAMPTZ;
    contact_phone_verified_at TIMESTAMPTZ;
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
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Checkout session payment intent or active merchant account is missing';
    END IF;

    SELECT profile.contact_version, profile.email_verified_at, profile.phone_verified_at
      INTO contact_version, contact_email_verified_at, contact_phone_verified_at
      FROM subscriber_contact_profiles profile
     WHERE profile.tenant_id = NEW.tenant_id
       AND profile.subscriber_id = intent_subscriber_id
     FOR UPDATE;
    IF NOT FOUND
       OR NEW.subscriber_contact_version IS NULL
       OR contact_version IS DISTINCT FROM NEW.subscriber_contact_version
       OR contact_email_verified_at IS NULL
       OR contact_phone_verified_at IS NULL THEN
        RAISE EXCEPTION 'Checkout session requires verified current subscriber contacts';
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

CREATE OR REPLACE FUNCTION guard_payment_gateway_checkout_session_immutable()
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
       OR NEW.subscriber_contact_version IS DISTINCT FROM OLD.subscriber_contact_version
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'Payment gateway checkout identity is immutable';
    END IF;
    IF OLD.status IN ('created', 'unknown', 'failed')
       AND NEW IS DISTINCT FROM OLD THEN
        RAISE EXCEPTION 'Terminal payment gateway checkout sessions are immutable';
    END IF;
    IF OLD.status = 'creating'
       AND NEW.status NOT IN ('creating', 'created', 'unknown', 'failed') THEN
        RAISE EXCEPTION 'Invalid payment gateway checkout state transition';
    END IF;
    RETURN NEW;
END;
$$;

CREATE FUNCTION invalidate_creating_checkout_after_contact_change()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.contact_version IS DISTINCT FROM OLD.contact_version THEN
        UPDATE payment_gateway_checkout_sessions AS checkout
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

CREATE TRIGGER subscriber_contact_profiles_invalidate_creating_checkout
AFTER UPDATE ON subscriber_contact_profiles
FOR EACH ROW EXECUTE FUNCTION invalidate_creating_checkout_after_contact_change();

COMMIT;
