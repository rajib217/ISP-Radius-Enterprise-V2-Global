-- Tenant-scoped manual and gateway payment intake with immutable ledger evidence.
BEGIN;

CREATE TABLE payment_number_counters (
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    numbering_year SMALLINT NOT NULL CHECK (numbering_year BETWEEN 2000 AND 9999),
    next_value BIGINT NOT NULL DEFAULT 1 CHECK (next_value > 0),
    PRIMARY KEY (tenant_id, numbering_year)
);

CREATE TABLE payment_posting_profiles (
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}'),
    channel VARCHAR(32) NOT NULL
        CHECK (channel IN ('cash', 'bank_transfer', 'mobile_financial_service', 'gateway')),
    settlement_account_id UUID NOT NULL,
    customer_credit_account_id UUID NOT NULL,
    PRIMARY KEY (tenant_id, currency, channel),
    FOREIGN KEY (tenant_id, settlement_account_id, currency)
        REFERENCES chart_of_accounts (tenant_id, id, currency) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, customer_credit_account_id, currency)
        REFERENCES chart_of_accounts (tenant_id, id, currency) ON DELETE RESTRICT,
    CHECK (settlement_account_id <> customer_credit_account_id)
);

CREATE TABLE payment_intents (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    subscriber_id UUID NOT NULL,
    provider VARCHAR(64) NOT NULL CHECK (length(provider) BETWEEN 2 AND 64),
    provider_order_reference VARCHAR(128) NOT NULL,
    amount NUMERIC(19,4) NOT NULL CHECK (amount > 0),
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}'),
    status VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'confirmed', 'failed', 'cancelled')),
    expires_at TIMESTAMPTZ NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_digest CHAR(64) NOT NULL CHECK (request_digest ~ '^[0-9a-f]{64}'),
    created_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    confirmed_at TIMESTAMPTZ,
    payment_id UUID,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, provider, provider_order_reference),
    UNIQUE (tenant_id, idempotency_key),
    FOREIGN KEY (tenant_id, subscriber_id)
        REFERENCES subscribers (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (created_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, created_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    CHECK (
        (status = 'confirmed' AND payment_id IS NOT NULL AND confirmed_at IS NOT NULL)
        OR
        (status IN ('pending', 'failed', 'cancelled')
         AND payment_id IS NULL AND confirmed_at IS NULL)
    )
);

CREATE TABLE payments (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    subscriber_id UUID NOT NULL,
    payment_number VARCHAR(40) NOT NULL,
    amount NUMERIC(19,4) NOT NULL CHECK (amount > 0),
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}'),
    channel VARCHAR(32) NOT NULL
        CHECK (channel IN ('cash', 'bank_transfer', 'mobile_financial_service', 'gateway')),
    source_kind VARCHAR(16) NOT NULL CHECK (source_kind IN ('manual', 'gateway')),
    provider VARCHAR(64),
    external_transaction_id VARCHAR(160),
    reference VARCHAR(160) NOT NULL,
    reason VARCHAR(500) NOT NULL,
    payer_name VARCHAR(160),
    received_at TIMESTAMPTZ NOT NULL,
    confirmed_at TIMESTAMPTZ NOT NULL,
    idempotency_key VARCHAR(256) NOT NULL,
    request_digest CHAR(64) NOT NULL CHECK (request_digest ~ '^[0-9a-f]{64}'),
    created_by UUID,
    payment_intent_id UUID,
    journal_entry_id UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, payment_number),
    UNIQUE (tenant_id, idempotency_key),
    UNIQUE (tenant_id, provider, external_transaction_id),
    UNIQUE (tenant_id, payment_intent_id),
    UNIQUE (tenant_id, journal_entry_id),
    FOREIGN KEY (tenant_id, subscriber_id)
        REFERENCES subscribers (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, payment_intent_id)
        REFERENCES payment_intents (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, journal_entry_id)
        REFERENCES journal_entries (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (created_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, created_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    CHECK (
        (source_kind = 'manual' AND channel IN ('cash', 'bank_transfer', 'mobile_financial_service')
         AND provider IS NULL AND external_transaction_id IS NULL
         AND payment_intent_id IS NULL AND created_by IS NOT NULL)
        OR
        (source_kind = 'gateway' AND channel = 'gateway'
         AND provider IS NOT NULL AND external_transaction_id IS NOT NULL
         AND payment_intent_id IS NOT NULL AND created_by IS NULL)
    )
);

ALTER TABLE payment_intents
    ADD CONSTRAINT payment_intents_payment_fk
    FOREIGN KEY (tenant_id, payment_id)
    REFERENCES payments (tenant_id, id) ON DELETE RESTRICT;

CREATE UNIQUE INDEX payments_manual_reference_unique
    ON payments (tenant_id, channel, reference)
    WHERE source_kind = 'manual';

CREATE INDEX payments_subscriber_created_idx
    ON payments (tenant_id, subscriber_id, confirmed_at DESC);
CREATE INDEX payment_intents_status_expiry_idx
    ON payment_intents (tenant_id, status, expires_at);

CREATE TABLE payment_gateway_events (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    provider VARCHAR(64) NOT NULL,
    provider_event_id VARCHAR(128) NOT NULL,
    payload_digest CHAR(64) NOT NULL CHECK (payload_digest ~ '^[0-9a-f]{64}'),
    event_type VARCHAR(32) NOT NULL,
    outcome VARCHAR(16) NOT NULL
        CHECK (outcome IN ('pending', 'confirmed', 'failed', 'cancelled', 'rejected')),
    payment_intent_id UUID,
    payment_id UUID,
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, provider, provider_event_id),
    FOREIGN KEY (tenant_id, payment_intent_id)
        REFERENCES payment_intents (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, payment_id)
        REFERENCES payments (tenant_id, id) ON DELETE RESTRICT
);

CREATE FUNCTION guard_payment_intent() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'pending' OR NEW.payment_id IS NOT NULL
           OR NEW.confirmed_at IS NOT NULL THEN
            RAISE EXCEPTION 'Payment intents must be created as pending';
        END IF;
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF OLD.status <> 'pending' THEN
            RAISE EXCEPTION 'Terminal payment intents cannot be deleted';
        END IF;
        RETURN OLD;
    END IF;
    IF OLD.status <> 'pending' THEN
        RAISE EXCEPTION 'Terminal payment intents are immutable';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.subscriber_id IS DISTINCT FROM OLD.subscriber_id
       OR NEW.provider IS DISTINCT FROM OLD.provider
       OR NEW.provider_order_reference IS DISTINCT FROM OLD.provider_order_reference
       OR NEW.amount IS DISTINCT FROM OLD.amount
       OR NEW.currency IS DISTINCT FROM OLD.currency
       OR NEW.expires_at IS DISTINCT FROM OLD.expires_at
       OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
       OR NEW.request_digest IS DISTINCT FROM OLD.request_digest
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'Payment intent identity fields are immutable';
    END IF;
    IF NEW.status NOT IN ('confirmed', 'failed', 'cancelled') THEN
        RAISE EXCEPTION 'Invalid payment intent state transition';
    END IF;
    IF NEW.status = 'confirmed' AND NOT EXISTS (
        SELECT 1 FROM payments p
         WHERE p.tenant_id = NEW.tenant_id AND p.id = NEW.payment_id
           AND p.payment_intent_id = NEW.id
    ) THEN
        RAISE EXCEPTION 'Confirmed payment intent must reference its payment';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER payment_intents_state_guard
BEFORE INSERT OR UPDATE OR DELETE ON payment_intents
FOR EACH ROW EXECUTE FUNCTION guard_payment_intent();

CREATE FUNCTION guard_payment_immutable() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    payment_status VARCHAR(16);
    payment_reference VARCHAR(96);
    journal_debit NUMERIC(19,4);
    journal_currency_count BIGINT;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Confirmed payments are immutable';
    END IF;
    SELECT status, reference INTO payment_status, payment_reference
      FROM journal_entries
     WHERE tenant_id = NEW.tenant_id AND id = NEW.journal_entry_id;
    SELECT COALESCE(SUM(amount) FILTER (WHERE side = 'debit'), 0),
           COUNT(DISTINCT currency)
      INTO journal_debit, journal_currency_count
      FROM journal_lines
     WHERE tenant_id = NEW.tenant_id AND journal_entry_id = NEW.journal_entry_id;
    IF payment_status <> 'posted' OR payment_reference <> NEW.payment_number
       OR journal_debit <> NEW.amount OR journal_currency_count <> 1
       OR EXISTS (
            SELECT 1 FROM journal_lines
             WHERE tenant_id = NEW.tenant_id
               AND journal_entry_id = NEW.journal_entry_id
               AND currency <> NEW.currency
       ) THEN
        RAISE EXCEPTION 'Payment must reference its posted, balanced payment journal';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER payments_immutable
BEFORE INSERT OR UPDATE OR DELETE ON payments
FOR EACH ROW EXECUTE FUNCTION guard_payment_immutable();

CREATE FUNCTION guard_payment_gateway_event_append_only() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Payment gateway events are append-only';
END;
$$;

CREATE TRIGGER payment_gateway_events_append_only
BEFORE UPDATE OR DELETE ON payment_gateway_events
FOR EACH ROW EXECUTE FUNCTION guard_payment_gateway_event_append_only();

COMMIT;
