-- Durable manual-review queue for provider-confirmed transactions flagged as risky.
-- Risk level 1 is evidence for review, never authority to post subscriber credit.
BEGIN;

CREATE TABLE payment_gateway_risk_reviews (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    provider VARCHAR(64) NOT NULL,
    gateway_account_key VARCHAR(64) NOT NULL,
    payment_intent_id UUID NOT NULL,
    provider_order_reference VARCHAR(128) NOT NULL,
    provider_validation_id VARCHAR(160) NOT NULL,
    external_transaction_id VARCHAR(160) NOT NULL,
    amount NUMERIC(19,4) NOT NULL CHECK (amount > 0),
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}'),
    provider_occurred_at TIMESTAMPTZ NOT NULL,
    payload_digest CHAR(64) NOT NULL CHECK (payload_digest ~ '^[0-9a-f]{64}$'),
    risk_level SMALLINT NOT NULL CHECK (risk_level = 1),
    status VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'cleared', 'rejected')),
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    reviewed_by UUID,
    reviewed_at TIMESTAMPTZ,
    review_reason VARCHAR(500),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, provider, gateway_account_key, provider_validation_id),
    UNIQUE (tenant_id, provider, gateway_account_key, external_transaction_id),
    FOREIGN KEY (tenant_id, provider, gateway_account_key)
        REFERENCES payment_gateway_accounts (tenant_id, provider, account_key)
        ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, payment_intent_id)
        REFERENCES payment_intents (tenant_id, id)
        ON DELETE RESTRICT,
    FOREIGN KEY (reviewed_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, reviewed_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id)
        ON DELETE RESTRICT,
    CHECK (
        (status = 'pending' AND reviewed_by IS NULL AND reviewed_at IS NULL
         AND review_reason IS NULL)
        OR
        (status IN ('cleared', 'rejected') AND reviewed_by IS NOT NULL
         AND reviewed_at IS NOT NULL AND review_reason IS NOT NULL
         AND length(btrim(review_reason)) BETWEEN 1 AND 500)
    )
);

CREATE INDEX payment_gateway_risk_reviews_queue_idx
    ON payment_gateway_risk_reviews (tenant_id, received_at)
    WHERE status = 'pending';

CREATE FUNCTION validate_payment_gateway_risk_review_intent()
RETURNS TRIGGER LANGUAGE plpgsql AS $risk_review_intent$
DECLARE
    intent RECORD;
BEGIN
    SELECT provider, gateway_account_key, provider_order_reference,
           amount, currency, created_at, expires_at
      INTO intent
      FROM payment_intents
     WHERE tenant_id = NEW.tenant_id AND id = NEW.payment_intent_id
     FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Risk review payment intent does not exist';
    END IF;
    IF intent.provider IS DISTINCT FROM NEW.provider
       OR intent.gateway_account_key IS DISTINCT FROM NEW.gateway_account_key
       OR intent.provider_order_reference IS DISTINCT FROM NEW.provider_order_reference
       OR intent.amount IS DISTINCT FROM NEW.amount
       OR intent.currency IS DISTINCT FROM NEW.currency
       OR NEW.provider_occurred_at < intent.created_at
       OR NEW.provider_occurred_at > intent.expires_at THEN
        RAISE EXCEPTION 'Risk review evidence does not match its payment intent';
    END IF;
    RETURN NEW;
END;
$risk_review_intent$;

CREATE TRIGGER payment_gateway_risk_reviews_intent_match
BEFORE INSERT ON payment_gateway_risk_reviews
FOR EACH ROW EXECUTE FUNCTION validate_payment_gateway_risk_review_intent();

CREATE FUNCTION guard_payment_gateway_risk_review()
RETURNS TRIGGER LANGUAGE plpgsql AS $risk_review_guard$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Payment gateway risk reviews cannot be deleted';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'pending' OR NEW.reviewed_by IS NOT NULL
           OR NEW.reviewed_at IS NOT NULL OR NEW.review_reason IS NOT NULL THEN
            RAISE EXCEPTION 'Risk reviews must enter the queue as pending';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status <> 'pending'
       OR NEW.status NOT IN ('cleared', 'rejected')
       OR NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.provider IS DISTINCT FROM OLD.provider
       OR NEW.gateway_account_key IS DISTINCT FROM OLD.gateway_account_key
       OR NEW.payment_intent_id IS DISTINCT FROM OLD.payment_intent_id
       OR NEW.provider_order_reference IS DISTINCT FROM OLD.provider_order_reference
       OR NEW.provider_validation_id IS DISTINCT FROM OLD.provider_validation_id
       OR NEW.external_transaction_id IS DISTINCT FROM OLD.external_transaction_id
       OR NEW.amount IS DISTINCT FROM OLD.amount
       OR NEW.currency IS DISTINCT FROM OLD.currency
       OR NEW.provider_occurred_at IS DISTINCT FROM OLD.provider_occurred_at
       OR NEW.payload_digest IS DISTINCT FROM OLD.payload_digest
       OR NEW.risk_level IS DISTINCT FROM OLD.risk_level
       OR NEW.received_at IS DISTINCT FROM OLD.received_at
       OR NEW.reviewed_by IS NULL OR NEW.reviewed_at IS NULL
       OR NEW.review_reason IS NULL
       OR length(btrim(NEW.review_reason)) NOT BETWEEN 1 AND 500 THEN
        RAISE EXCEPTION 'Invalid or immutable payment gateway risk review transition';
    END IF;
    RETURN NEW;
END;
$risk_review_guard$;

CREATE TRIGGER payment_gateway_risk_reviews_guard
BEFORE INSERT OR UPDATE OR DELETE ON payment_gateway_risk_reviews
FOR EACH ROW EXECUTE FUNCTION guard_payment_gateway_risk_review();

COMMIT;
