-- Immutable manual refund recording against unallocated customer credit.
BEGIN;

CREATE TABLE payment_refunds (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    payment_id UUID NOT NULL,
    amount NUMERIC(19,4) NOT NULL CHECK (amount > 0),
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    refund_channel VARCHAR(32) NOT NULL
        CHECK (refund_channel IN ('cash', 'bank_transfer', 'mobile_financial_service', 'gateway')),
    external_reference VARCHAR(160) NOT NULL
        CHECK (length(btrim(external_reference)) BETWEEN 1 AND 160),
    reason VARCHAR(500) NOT NULL CHECK (length(btrim(reason)) BETWEEN 3 AND 500),
    refunded_at TIMESTAMPTZ NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL
        CHECK (length(btrim(idempotency_key)) BETWEEN 8 AND 128),
    request_digest CHAR(64) NOT NULL CHECK (request_digest ~ '^[0-9a-f]{64}$'),
    created_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    journal_entry_id UUID NOT NULL,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, idempotency_key),
    UNIQUE (tenant_id, external_reference),
    UNIQUE (tenant_id, journal_entry_id),
    FOREIGN KEY (tenant_id, payment_id)
        REFERENCES payments (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, journal_entry_id)
        REFERENCES journal_entries (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (created_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, created_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT
);

CREATE INDEX payment_refunds_payment_created_idx
    ON payment_refunds (tenant_id, payment_id, refunded_at DESC, id);

CREATE FUNCTION guard_payment_refund_insert() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    payment_amount NUMERIC(19,4);
    payment_currency CHAR(3);
    payment_channel VARCHAR(32);
    payment_confirmed_at TIMESTAMPTZ;
    payment_journal_id UUID;
    net_allocated NUMERIC(19,4);
    total_refunded NUMERIC(19,4);
    journal_status VARCHAR(16);
    journal_reference VARCHAR(96);
    journal_debit NUMERIC(19,4);
    journal_currency_count BIGINT;
BEGIN
    SELECT amount, currency, channel, confirmed_at, journal_entry_id
      INTO payment_amount, payment_currency, payment_channel, payment_confirmed_at, payment_journal_id
      FROM payments
     WHERE tenant_id = NEW.tenant_id AND id = NEW.payment_id
     FOR UPDATE;

    IF payment_amount IS NULL THEN
        RAISE EXCEPTION 'Payment not found for refund';
    END IF;
    IF NEW.refunded_at < payment_confirmed_at THEN
        RAISE EXCEPTION 'Refund timestamp cannot precede payment confirmation';
    END IF;
    IF NEW.currency <> payment_currency OR NEW.refund_channel <> payment_channel THEN
        RAISE EXCEPTION 'Refund currency and channel must match the original payment';
    END IF;

    SELECT
        COALESCE((
            SELECT SUM(a.amount) FROM payment_allocations a
             WHERE a.tenant_id = NEW.tenant_id AND a.payment_id = NEW.payment_id
        ), 0) - COALESCE((
            SELECT SUM(r.amount)
              FROM payment_allocation_reversals r
              JOIN payment_allocations a
                ON a.tenant_id = r.tenant_id AND a.id = r.allocation_id
             WHERE a.tenant_id = NEW.tenant_id AND a.payment_id = NEW.payment_id
        ), 0)
      INTO net_allocated;
    SELECT COALESCE(SUM(amount), 0)
      INTO total_refunded
      FROM payment_refunds
     WHERE tenant_id = NEW.tenant_id AND payment_id = NEW.payment_id;

    IF NEW.amount > payment_amount - net_allocated - total_refunded THEN
        RAISE EXCEPTION 'Refund exceeds available unallocated customer credit';
    END IF;

    SELECT status, reference INTO journal_status, journal_reference
      FROM journal_entries
     WHERE tenant_id = NEW.tenant_id AND id = NEW.journal_entry_id;
    SELECT COALESCE(SUM(amount) FILTER (WHERE side = 'debit'), 0),
           COUNT(DISTINCT currency)
      INTO journal_debit, journal_currency_count
      FROM journal_lines
     WHERE tenant_id = NEW.tenant_id AND journal_entry_id = NEW.journal_entry_id;

    IF journal_status <> 'posted'
       OR journal_reference <> ('REFUND-' || NEW.id::text)
       OR journal_debit <> NEW.amount
       OR journal_currency_count <> 1
       OR NOT EXISTS (
            SELECT 1
              FROM payments payment
              JOIN journal_entries source_journal
                ON source_journal.tenant_id = payment.tenant_id
               AND source_journal.id = payment.journal_entry_id
               AND source_journal.status = 'posted'
              JOIN journal_lines source_debit
                ON source_debit.tenant_id = payment.tenant_id
               AND source_debit.journal_entry_id = payment.journal_entry_id
               AND source_debit.side = 'debit'
               AND source_debit.amount = payment.amount
               AND source_debit.currency = payment.currency
              JOIN chart_of_accounts settlement
                ON settlement.tenant_id = payment.tenant_id
               AND settlement.id = source_debit.account_id
               AND settlement.currency = payment.currency
              JOIN journal_lines source_credit
                ON source_credit.tenant_id = payment.tenant_id
               AND source_credit.journal_entry_id = payment.journal_entry_id
               AND source_credit.side = 'credit'
               AND source_credit.amount = payment.amount
               AND source_credit.currency = payment.currency
              JOIN chart_of_accounts customer_credit
                ON customer_credit.tenant_id = payment.tenant_id
               AND customer_credit.id = source_credit.account_id
               AND customer_credit.currency = payment.currency
              JOIN journal_lines refund_debit
                ON refund_debit.tenant_id = NEW.tenant_id
               AND refund_debit.journal_entry_id = NEW.journal_entry_id
               AND refund_debit.side = 'debit'
               AND refund_debit.account_id = source_credit.account_id
              JOIN journal_lines refund_credit
                ON refund_credit.tenant_id = NEW.tenant_id
               AND refund_credit.journal_entry_id = NEW.journal_entry_id
               AND refund_credit.side = 'credit'
               AND refund_credit.account_id = source_debit.account_id
             WHERE payment.tenant_id = NEW.tenant_id
               AND payment.id = NEW.payment_id
               AND payment.currency = NEW.currency
               AND settlement.account_type = 'asset' AND settlement.is_active
               AND customer_credit.account_type = 'liability' AND customer_credit.is_active
               AND refund_debit.amount = NEW.amount
               AND refund_credit.amount = NEW.amount
       )
       OR EXISTS (
            SELECT 1 FROM journal_lines
             WHERE tenant_id = NEW.tenant_id
               AND journal_entry_id = NEW.journal_entry_id
               AND currency <> NEW.currency
       ) THEN
        RAISE EXCEPTION 'Refund must reference its posted, balanced source-account journal';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER payment_refunds_insert_guard
BEFORE INSERT ON payment_refunds
FOR EACH ROW EXECUTE FUNCTION guard_payment_refund_insert();

CREATE FUNCTION prevent_payment_refund_history_mutation() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Payment refund history is append-only';
END;
$$;

CREATE TRIGGER payment_refunds_append_only
BEFORE UPDATE OR DELETE ON payment_refunds
FOR EACH ROW EXECUTE FUNCTION prevent_payment_refund_history_mutation();


-- A refund consumes customer credit, so later allocations must see refunded value.
CREATE FUNCTION guard_payment_allocation_refund_balance() RETURNS TRIGGER
LANGUAGE plpgsql AS $
DECLARE
    payment_amount NUMERIC(19,4);
    net_allocated NUMERIC(19,4);
    total_refunded NUMERIC(19,4);
BEGIN
    SELECT amount INTO payment_amount
      FROM payments
     WHERE tenant_id = NEW.tenant_id AND id = NEW.payment_id
     FOR UPDATE;
    IF payment_amount IS NULL THEN
        RAISE EXCEPTION 'Payment not found for allocation';
    END IF;

    SELECT
        COALESCE((
            SELECT SUM(a.amount) FROM payment_allocations a
             WHERE a.tenant_id = NEW.tenant_id AND a.payment_id = NEW.payment_id
        ), 0) - COALESCE((
            SELECT SUM(r.amount)
              FROM payment_allocation_reversals r
              JOIN payment_allocations a
                ON a.tenant_id = r.tenant_id AND a.id = r.allocation_id
             WHERE a.tenant_id = NEW.tenant_id AND a.payment_id = NEW.payment_id
        ), 0)
      INTO net_allocated;
    SELECT COALESCE(SUM(amount), 0)
      INTO total_refunded
      FROM payment_refunds
     WHERE tenant_id = NEW.tenant_id AND payment_id = NEW.payment_id;

    IF NEW.amount > payment_amount - net_allocated - total_refunded THEN
        RAISE EXCEPTION 'Payment allocation exceeds available credit after refunds';
    END IF;
    RETURN NEW;
END;
$;

CREATE TRIGGER payment_allocations_refund_balance_guard
BEFORE INSERT ON payment_allocations
FOR EACH ROW EXECUTE FUNCTION guard_payment_allocation_refund_balance();

COMMIT;
