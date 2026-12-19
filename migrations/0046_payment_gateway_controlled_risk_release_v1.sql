-- One-time, audited release of a separately approved provider risk review.
BEGIN;

ALTER TABLE payment_gateway_risk_reviews
    ADD COLUMN released_at TIMESTAMPTZ,
    ADD COLUMN released_payment_id UUID,
    ADD CONSTRAINT payment_gateway_risk_reviews_release_pair_check
        CHECK ((released_at IS NULL) = (released_payment_id IS NULL)),
    ADD CONSTRAINT payment_gateway_risk_reviews_release_payment_fk
        FOREIGN KEY (tenant_id, released_payment_id)
        REFERENCES payments (tenant_id, id)
        ON DELETE RESTRICT;

CREATE OR REPLACE FUNCTION validate_payment_gateway_risk_review_intent()
RETURNS TRIGGER LANGUAGE plpgsql AS $risk_review_intent$
DECLARE
    intent RECORD;
BEGIN
    SELECT provider, gateway_account_key, provider_order_reference,
           amount, currency, created_at, expires_at, status
      INTO intent
      FROM payment_intents
     WHERE tenant_id = NEW.tenant_id AND id = NEW.payment_intent_id
     FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Risk review payment intent does not exist';
    END IF;
    IF intent.status IS DISTINCT FROM 'pending' THEN
        RAISE EXCEPTION 'Risk review must be recorded before payment confirmation';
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

CREATE INDEX payment_gateway_risk_reviews_unreleased_intent_idx
    ON payment_gateway_risk_reviews (tenant_id, payment_intent_id)
    WHERE status = 'cleared' AND released_at IS NULL;

CREATE OR REPLACE FUNCTION guard_payment_gateway_risk_review()
RETURNS TRIGGER LANGUAGE plpgsql AS $risk_review_guard$
DECLARE
    posted_payment RECORD;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Payment gateway risk reviews cannot be deleted';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'pending' OR NEW.review_requested_by IS NOT NULL
           OR NEW.review_requested_at IS NOT NULL OR NEW.reviewed_by IS NOT NULL
           OR NEW.reviewed_at IS NOT NULL OR NEW.review_reason IS NOT NULL
           OR NEW.released_at IS NOT NULL OR NEW.released_payment_id IS NOT NULL THEN
            RAISE EXCEPTION 'Risk reviews must enter the queue as pending';
        END IF;
        RETURN NEW;
    END IF;

    IF NEW.id IS DISTINCT FROM OLD.id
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
       OR NEW.received_at IS DISTINCT FROM OLD.received_at THEN
        RAISE EXCEPTION 'Risk review provider evidence is immutable';
    END IF;

    IF OLD.status IN ('cleared', 'rejected') THEN
        IF OLD.status = 'cleared'
           AND OLD.released_at IS NULL
           AND OLD.released_payment_id IS NULL
           AND NEW.status = OLD.status
           AND NEW.review_requested_by IS NOT DISTINCT FROM OLD.review_requested_by
           AND NEW.review_requested_at IS NOT DISTINCT FROM OLD.review_requested_at
           AND NEW.reviewed_by IS NOT DISTINCT FROM OLD.reviewed_by
           AND NEW.reviewed_at IS NOT DISTINCT FROM OLD.reviewed_at
           AND NEW.review_reason IS NOT DISTINCT FROM OLD.review_reason
           AND NEW.released_at IS NOT NULL
           AND NEW.released_payment_id IS NOT NULL
           AND NEW.released_at >= OLD.reviewed_at THEN
            SELECT source_kind, provider, gateway_account_key, external_transaction_id,
                   amount, currency, payment_intent_id
              INTO posted_payment
              FROM payments
             WHERE tenant_id = NEW.tenant_id AND id = NEW.released_payment_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Released payment does not exist';
            END IF;
            IF posted_payment.source_kind IS DISTINCT FROM 'gateway'
               OR posted_payment.provider IS DISTINCT FROM NEW.provider
               OR posted_payment.gateway_account_key IS DISTINCT FROM NEW.gateway_account_key
               OR posted_payment.external_transaction_id IS DISTINCT FROM NEW.external_transaction_id
               OR posted_payment.amount IS DISTINCT FROM NEW.amount
               OR posted_payment.currency IS DISTINCT FROM NEW.currency
               OR posted_payment.payment_intent_id IS DISTINCT FROM NEW.payment_intent_id THEN
                RAISE EXCEPTION 'Released payment does not match immutable risk review evidence';
            END IF;
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'Risk review decision is terminal';
    END IF;

    IF NEW.released_at IS DISTINCT FROM OLD.released_at
       OR NEW.released_payment_id IS DISTINCT FROM OLD.released_payment_id THEN
        RAISE EXCEPTION 'Risk review can only be released after approval';
    END IF;

    IF OLD.status = 'pending' THEN
        IF NEW.status <> 'approval_pending'
           OR NEW.review_requested_by IS NULL
           OR NEW.review_requested_at IS NULL
           OR NEW.reviewed_by IS NOT NULL OR NEW.reviewed_at IS NOT NULL
           OR NEW.review_reason IS NOT NULL THEN
            RAISE EXCEPTION 'Risk review must be requested before a separate approval';
        END IF;
    ELSIF OLD.status = 'approval_pending' THEN
        IF NEW.status NOT IN ('cleared', 'rejected')
           OR NEW.review_requested_by IS DISTINCT FROM OLD.review_requested_by
           OR NEW.review_requested_at IS DISTINCT FROM OLD.review_requested_at
           OR NEW.reviewed_by IS NULL
           OR NEW.reviewed_by = OLD.review_requested_by
           OR NEW.reviewed_at IS NULL
           OR NEW.review_reason IS NULL
           OR length(btrim(NEW.review_reason)) NOT BETWEEN 1 AND 500 THEN
            RAISE EXCEPTION 'Risk review decision requires a different operator';
        END IF;
    ELSE
        RAISE EXCEPTION 'Risk review decision is terminal';
    END IF;
    RETURN NEW;
END;
$risk_review_guard$;

COMMIT;
