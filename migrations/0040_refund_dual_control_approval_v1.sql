-- Dual-control approval and reservation for manual payment refunds.
BEGIN;

CREATE TABLE payment_refund_approval_requests (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    payment_id UUID NOT NULL,
    requester_user_id UUID NOT NULL,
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
    status VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected', 'expired', 'recorded')),
    requested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    decided_at TIMESTAMPTZ,
    approver_user_id UUID,
    decision_reason VARCHAR(500),
    recorded_at TIMESTAMPTZ,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, idempotency_key),
    UNIQUE (tenant_id, external_reference),
    UNIQUE (tenant_id, id, payment_id),
    FOREIGN KEY (tenant_id, payment_id) REFERENCES payments(tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, requester_user_id)
        REFERENCES operator_tenant_memberships(tenant_id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, approver_user_id)
        REFERENCES operator_tenant_memberships(tenant_id, user_id) ON DELETE RESTRICT,
    CHECK (requester_user_id <> approver_user_id OR approver_user_id IS NULL),
    CHECK (expires_at > requested_at AND expires_at <= requested_at + interval '24 hours'),
    CHECK ((status IN ('approved', 'rejected', 'recorded')) = (decided_at IS NOT NULL)),
    CHECK ((status IN ('approved', 'rejected', 'recorded')) = (approver_user_id IS NOT NULL)),
    CHECK ((status = 'recorded') = (recorded_at IS NOT NULL))
);

CREATE UNIQUE INDEX payment_refund_one_active_request_per_payment_reference_idx
    ON payment_refund_approval_requests (tenant_id, payment_id, external_reference);
CREATE INDEX payment_refund_approval_queue_idx
    ON payment_refund_approval_requests (tenant_id, requested_at, id)
    WHERE status = 'pending';
CREATE INDEX payment_refund_reservation_idx
    ON payment_refund_approval_requests (tenant_id, payment_id, expires_at)
    WHERE status IN ('pending', 'approved');


CREATE FUNCTION guard_payment_refund_approval_request_insert() RETURNS TRIGGER
LANGUAGE plpgsql AS $refund_request_guard$
DECLARE
    payment_amount NUMERIC(19,4);
    payment_currency CHAR(3);
    payment_channel VARCHAR(32);
    payment_confirmed_at TIMESTAMPTZ;
    net_allocated NUMERIC(19,4);
    total_refunded NUMERIC(19,4);
    reserved_amount NUMERIC(19,4);
BEGIN
    SELECT amount,currency,channel,confirmed_at
      INTO payment_amount,payment_currency,payment_channel,payment_confirmed_at
      FROM payments
     WHERE tenant_id=NEW.tenant_id AND id=NEW.payment_id
     FOR UPDATE;
    IF payment_amount IS NULL THEN RAISE EXCEPTION 'Payment not found for refund approval'; END IF;
    IF NEW.currency<>payment_currency OR NEW.refund_channel<>payment_channel
       OR NEW.refunded_at<payment_confirmed_at OR NEW.refunded_at>now()+interval '5 minutes' THEN
        RAISE EXCEPTION 'Refund approval terms do not match the original payment';
    END IF;
    SELECT
        COALESCE((SELECT SUM(a.amount) FROM payment_allocations a
                   WHERE a.tenant_id=NEW.tenant_id AND a.payment_id=NEW.payment_id),0)
        - COALESCE((SELECT SUM(r.amount) FROM payment_allocation_reversals r
                    JOIN payment_allocations a ON a.tenant_id=r.tenant_id AND a.id=r.allocation_id
                    WHERE a.tenant_id=NEW.tenant_id AND a.payment_id=NEW.payment_id),0)
      INTO net_allocated;
    SELECT COALESCE(SUM(amount),0) INTO total_refunded
      FROM payment_refunds WHERE tenant_id=NEW.tenant_id AND payment_id=NEW.payment_id;
    SELECT COALESCE(SUM(amount),0) INTO reserved_amount
      FROM payment_refund_approval_requests
     WHERE tenant_id=NEW.tenant_id AND payment_id=NEW.payment_id
       AND status IN ('pending','approved') AND expires_at>now();
    IF NEW.amount>payment_amount-net_allocated-total_refunded-reserved_amount THEN
        RAISE EXCEPTION 'Refund approval exceeds available unallocated customer credit';
    END IF;
    IF EXISTS (SELECT 1 FROM payment_refunds
                WHERE tenant_id=NEW.tenant_id AND external_reference=NEW.external_reference) THEN
        RAISE EXCEPTION 'Refund external reference was already recorded';
    END IF;
    RETURN NEW;
END;
$refund_request_guard$;
CREATE TRIGGER payment_refund_approval_request_insert_guard
BEFORE INSERT ON payment_refund_approval_requests
FOR EACH ROW EXECUTE FUNCTION guard_payment_refund_approval_request_insert();

CREATE TABLE payment_refund_approval_events (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    request_id UUID NOT NULL,
    actor_user_id UUID NOT NULL,
    action VARCHAR(16) NOT NULL CHECK (action IN ('requested', 'approved', 'rejected', 'expired', 'recorded')),
    reason VARCHAR(500),
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, request_id)
        REFERENCES payment_refund_approval_requests(tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, actor_user_id)
        REFERENCES operator_tenant_memberships(tenant_id, user_id) ON DELETE RESTRICT
);
CREATE INDEX payment_refund_approval_events_request_idx
    ON payment_refund_approval_events (tenant_id, request_id, occurred_at, id);

CREATE FUNCTION prevent_payment_refund_approval_event_mutation() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Refund approval events are append-only';
END;
$$;
CREATE TRIGGER payment_refund_approval_events_append_only
BEFORE UPDATE OR DELETE ON payment_refund_approval_events
FOR EACH ROW EXECUTE FUNCTION prevent_payment_refund_approval_event_mutation();

CREATE TRIGGER payment_refund_approval_requests_no_delete
BEFORE DELETE ON payment_refund_approval_requests
FOR EACH ROW EXECUTE FUNCTION prevent_payment_refund_approval_event_mutation();

CREATE FUNCTION guard_payment_refund_approval_request_update() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.tenant_id, NEW.id, NEW.payment_id, NEW.requester_user_id,
        NEW.amount, NEW.currency, NEW.refund_channel, NEW.external_reference,
        NEW.reason, NEW.refunded_at, NEW.idempotency_key, NEW.request_digest,
        NEW.requested_at, NEW.expires_at)
       IS DISTINCT FROM
       (OLD.tenant_id, OLD.id, OLD.payment_id, OLD.requester_user_id,
        OLD.amount, OLD.currency, OLD.refund_channel, OLD.external_reference,
        OLD.reason, OLD.refunded_at, OLD.idempotency_key, OLD.request_digest,
        OLD.requested_at, OLD.expires_at) THEN
        RAISE EXCEPTION 'Refund approval request terms are immutable';
    END IF;
    IF OLD.status <> 'pending' OR NEW.status NOT IN ('approved', 'rejected', 'expired') THEN
        IF NOT (OLD.status = 'approved' AND NEW.status = 'recorded') THEN
            RAISE EXCEPTION 'Invalid refund approval state transition';
        END IF;
    END IF;
    IF OLD.status <> 'pending' AND
       (NEW.approver_user_id, NEW.decided_at, NEW.decision_reason)
       IS DISTINCT FROM
       (OLD.approver_user_id, OLD.decided_at, OLD.decision_reason) THEN
        RAISE EXCEPTION 'Refund approval decision metadata is immutable';
    END IF;
    IF NEW.status IN ('approved', 'rejected') AND
       (NEW.approver_user_id IS NULL OR NEW.approver_user_id = NEW.requester_user_id) THEN
        RAISE EXCEPTION 'Refund approval requires a different operator';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER payment_refund_approval_request_guard
BEFORE UPDATE ON payment_refund_approval_requests
FOR EACH ROW EXECUTE FUNCTION guard_payment_refund_approval_request_update();

ALTER TABLE payment_refunds
    ADD COLUMN approval_request_id UUID;

ALTER TABLE payment_refunds
    ADD CONSTRAINT payment_refunds_approval_request_fk
    FOREIGN KEY (tenant_id, approval_request_id, payment_id)
    REFERENCES payment_refund_approval_requests (tenant_id, id, payment_id)
    ON DELETE RESTRICT;

CREATE UNIQUE INDEX payment_refunds_approval_request_idx
    ON payment_refunds (tenant_id, approval_request_id)
    WHERE approval_request_id IS NOT NULL;

CREATE OR REPLACE FUNCTION guard_payment_refund_insert() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    payment_amount NUMERIC(19,4);
    payment_currency CHAR(3);
    payment_channel VARCHAR(32);
    payment_confirmed_at TIMESTAMPTZ;
    net_allocated NUMERIC(19,4);
    total_refunded NUMERIC(19,4);
    reserved_amount NUMERIC(19,4);
    approval RECORD;
    journal_status VARCHAR(16);
    journal_reference VARCHAR(96);
    journal_debit NUMERIC(19,4);
    journal_currency_count BIGINT;
BEGIN
    SELECT amount, currency, channel, confirmed_at
      INTO payment_amount, payment_currency, payment_channel, payment_confirmed_at
      FROM payments
     WHERE tenant_id = NEW.tenant_id AND id = NEW.payment_id
     FOR UPDATE;
    IF payment_amount IS NULL THEN RAISE EXCEPTION 'Payment not found for refund'; END IF;
    IF NEW.refunded_at < payment_confirmed_at THEN
        RAISE EXCEPTION 'Refund timestamp cannot precede payment confirmation';
    END IF;
    IF NEW.currency <> payment_currency OR NEW.refund_channel <> payment_channel THEN
        RAISE EXCEPTION 'Refund currency and channel must match the original payment';
    END IF;

    SELECT * INTO approval
      FROM payment_refund_approval_requests
     WHERE tenant_id = NEW.tenant_id AND id = NEW.approval_request_id
       AND payment_id = NEW.payment_id
     FOR UPDATE;
    IF approval.id IS NULL OR approval.status <> 'approved'
       OR approval.expires_at <= now()
       OR approval.requester_user_id <> NEW.created_by
       OR approval.approver_user_id = NEW.created_by
       OR approval.amount <> NEW.amount
       OR approval.currency <> NEW.currency
       OR approval.refund_channel <> NEW.refund_channel
       OR approval.external_reference <> NEW.external_reference
       OR approval.reason <> NEW.reason
       OR approval.refunded_at <> NEW.refunded_at THEN
        RAISE EXCEPTION 'Refund requires a matching, unexpired, independently approved request';
    END IF;

    SELECT
        COALESCE((SELECT SUM(a.amount) FROM payment_allocations a
                   WHERE a.tenant_id = NEW.tenant_id AND a.payment_id = NEW.payment_id), 0)
        - COALESCE((SELECT SUM(r.amount) FROM payment_allocation_reversals r
                    JOIN payment_allocations a ON a.tenant_id = r.tenant_id AND a.id = r.allocation_id
                    WHERE a.tenant_id = NEW.tenant_id AND a.payment_id = NEW.payment_id), 0)
      INTO net_allocated;
    SELECT COALESCE(SUM(amount), 0) INTO total_refunded
      FROM payment_refunds WHERE tenant_id = NEW.tenant_id AND payment_id = NEW.payment_id;
    SELECT COALESCE(SUM(amount), 0) INTO reserved_amount
      FROM payment_refund_approval_requests
     WHERE tenant_id = NEW.tenant_id AND payment_id = NEW.payment_id
       AND status IN ('pending', 'approved') AND expires_at > now()
       AND id <> NEW.approval_request_id;
    IF NEW.amount > payment_amount - net_allocated - total_refunded - reserved_amount THEN
        RAISE EXCEPTION 'Refund exceeds available unallocated customer credit after reservations';
    END IF;

    SELECT status, reference INTO journal_status, journal_reference
      FROM journal_entries WHERE tenant_id = NEW.tenant_id AND id = NEW.journal_entry_id;
    SELECT COALESCE(SUM(amount) FILTER (WHERE side = 'debit'), 0),
           COUNT(DISTINCT currency)
      INTO journal_debit, journal_currency_count
      FROM journal_lines WHERE tenant_id = NEW.tenant_id AND journal_entry_id = NEW.journal_entry_id;
    IF journal_status <> 'posted'
       OR journal_reference <> ('REFUND-' || NEW.id::text)
       OR journal_debit <> NEW.amount OR journal_currency_count <> 1
       OR NOT EXISTS (
            SELECT 1
              FROM payments payment
              JOIN journal_entries source_journal
                ON source_journal.tenant_id = payment.tenant_id
               AND source_journal.id = payment.journal_entry_id AND source_journal.status = 'posted'
              JOIN journal_lines source_debit
                ON source_debit.tenant_id = payment.tenant_id
               AND source_debit.journal_entry_id = payment.journal_entry_id
               AND source_debit.side = 'debit' AND source_debit.amount = payment.amount
               AND source_debit.currency = payment.currency
              JOIN chart_of_accounts settlement
                ON settlement.tenant_id = payment.tenant_id
               AND settlement.id = source_debit.account_id AND settlement.currency = payment.currency
              JOIN journal_lines source_credit
                ON source_credit.tenant_id = payment.tenant_id
               AND source_credit.journal_entry_id = payment.journal_entry_id
               AND source_credit.side = 'credit' AND source_credit.amount = payment.amount
               AND source_credit.currency = payment.currency
              JOIN chart_of_accounts customer_credit
                ON customer_credit.tenant_id = payment.tenant_id
               AND customer_credit.id = source_credit.account_id AND customer_credit.currency = payment.currency
              JOIN journal_lines refund_debit
                ON refund_debit.tenant_id = NEW.tenant_id
               AND refund_debit.journal_entry_id = NEW.journal_entry_id
               AND refund_debit.side = 'debit' AND refund_debit.account_id = source_credit.account_id
              JOIN journal_lines refund_credit
                ON refund_credit.tenant_id = NEW.tenant_id
               AND refund_credit.journal_entry_id = NEW.journal_entry_id
               AND refund_credit.side = 'credit' AND refund_credit.account_id = source_debit.account_id
             WHERE payment.tenant_id = NEW.tenant_id AND payment.id = NEW.payment_id
               AND payment.currency = NEW.currency
               AND settlement.account_type = 'asset' AND settlement.is_active
               AND customer_credit.account_type = 'liability' AND customer_credit.is_active
               AND refund_debit.amount = NEW.amount AND refund_credit.amount = NEW.amount
       )
       OR EXISTS (SELECT 1 FROM journal_lines WHERE tenant_id = NEW.tenant_id
                   AND journal_entry_id = NEW.journal_entry_id AND currency <> NEW.currency) THEN
        RAISE EXCEPTION 'Refund must reference its posted, balanced source-account journal';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION guard_payment_allocation_refund_balance() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    payment_amount NUMERIC(19,4);
    net_allocated NUMERIC(19,4);
    total_refunded NUMERIC(19,4);
    reserved_amount NUMERIC(19,4);
BEGIN
    SELECT amount INTO payment_amount FROM payments
     WHERE tenant_id = NEW.tenant_id AND id = NEW.payment_id FOR UPDATE;
    IF payment_amount IS NULL THEN RAISE EXCEPTION 'Payment not found for allocation'; END IF;
    SELECT
        COALESCE((SELECT SUM(a.amount) FROM payment_allocations a
                   WHERE a.tenant_id = NEW.tenant_id AND a.payment_id = NEW.payment_id), 0)
        - COALESCE((SELECT SUM(r.amount) FROM payment_allocation_reversals r
                    JOIN payment_allocations a ON a.tenant_id = r.tenant_id AND a.id = r.allocation_id
                    WHERE a.tenant_id = NEW.tenant_id AND a.payment_id = NEW.payment_id), 0)
      INTO net_allocated;
    SELECT COALESCE(SUM(amount), 0) INTO total_refunded
      FROM payment_refunds WHERE tenant_id = NEW.tenant_id AND payment_id = NEW.payment_id;
    SELECT COALESCE(SUM(amount), 0) INTO reserved_amount
      FROM payment_refund_approval_requests
     WHERE tenant_id = NEW.tenant_id AND payment_id = NEW.payment_id
       AND status IN ('pending', 'approved') AND expires_at > now();
    IF NEW.amount > payment_amount - net_allocated - total_refunded - reserved_amount THEN
        RAISE EXCEPTION 'Payment allocation exceeds available credit after refunds and reservations';
    END IF;
    RETURN NEW;
END;
$$;

COMMIT;
