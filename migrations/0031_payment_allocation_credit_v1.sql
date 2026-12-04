-- Immutable payment-to-invoice allocation and customer-credit application.
BEGIN;

ALTER TABLE payments
    ADD CONSTRAINT payments_tenant_id_currency_key UNIQUE (tenant_id, id, currency);
ALTER TABLE invoices
    ADD CONSTRAINT invoices_tenant_id_id_currency_key UNIQUE (tenant_id, id, currency);

CREATE TABLE payment_allocations (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    payment_id UUID NOT NULL,
    invoice_id UUID NOT NULL,
    subscriber_id UUID NOT NULL,
    amount NUMERIC(19,4) NOT NULL CHECK (amount > 0),
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}'),
    idempotency_key VARCHAR(128) NOT NULL,
    request_digest CHAR(64) NOT NULL CHECK (request_digest ~ '^[0-9a-f]{64}'),
    created_by UUID NOT NULL,
    journal_entry_id UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, idempotency_key),
    UNIQUE (tenant_id, journal_entry_id),
    FOREIGN KEY (tenant_id, payment_id, currency)
        REFERENCES payments (tenant_id, id, currency) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, invoice_id, currency)
        REFERENCES invoices (tenant_id, id, currency) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, subscriber_id)
        REFERENCES subscribers (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (created_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, created_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, journal_entry_id)
        REFERENCES journal_entries (tenant_id, id) ON DELETE RESTRICT
);

CREATE INDEX payment_allocations_payment_idx
    ON payment_allocations (tenant_id, payment_id);
CREATE INDEX payment_allocations_invoice_idx
    ON payment_allocations (tenant_id, invoice_id);
CREATE INDEX payment_allocations_subscriber_idx
    ON payment_allocations (tenant_id, subscriber_id, currency);

CREATE FUNCTION guard_payment_allocation() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    payment_subscriber UUID;
    payment_amount NUMERIC(19,4);
    payment_status VARCHAR(16);
    invoice_subscriber UUID;
    invoice_total NUMERIC(19,4);
    invoice_status VARCHAR(16);
    payment_allocated NUMERIC(19,4);
    invoice_allocated NUMERIC(19,4);
    journal_status VARCHAR(16);
    journal_reference VARCHAR(96);
    journal_debits NUMERIC(19,4);
    journal_credits NUMERIC(19,4);
    journal_currency_count BIGINT;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Payment allocations are immutable';
    END IF;

    SELECT subscriber_id, amount, 'confirmed'
      INTO payment_subscriber, payment_amount, payment_status
      FROM payments
     WHERE tenant_id = NEW.tenant_id AND id = NEW.payment_id
     FOR UPDATE;
    IF payment_subscriber IS NULL OR payment_status <> 'confirmed' THEN
        RAISE EXCEPTION 'Allocation requires a confirmed payment';
    END IF;

    SELECT subscriber_id, total, status
      INTO invoice_subscriber, invoice_total, invoice_status
      FROM invoices
     WHERE tenant_id = NEW.tenant_id AND id = NEW.invoice_id
     FOR UPDATE;
    IF invoice_subscriber IS NULL OR invoice_status <> 'issued' THEN
        RAISE EXCEPTION 'Allocation requires an issued invoice';
    END IF;
    IF payment_subscriber <> invoice_subscriber
       OR NEW.subscriber_id <> payment_subscriber THEN
        RAISE EXCEPTION 'Payment and invoice must belong to the same subscriber';
    END IF;

    SELECT COALESCE(SUM(amount), 0) INTO payment_allocated
      FROM payment_allocations
     WHERE tenant_id = NEW.tenant_id AND payment_id = NEW.payment_id;
    SELECT COALESCE(SUM(amount), 0) INTO invoice_allocated
      FROM payment_allocations
     WHERE tenant_id = NEW.tenant_id AND invoice_id = NEW.invoice_id;
    IF payment_allocated + NEW.amount > payment_amount THEN
        RAISE EXCEPTION 'Allocation exceeds the payment's available amount';
    END IF;
    IF invoice_allocated + NEW.amount > invoice_total THEN
        RAISE EXCEPTION 'Allocation exceeds the invoice's outstanding amount';
    END IF;

    SELECT status, reference INTO journal_status, journal_reference
      FROM journal_entries
     WHERE tenant_id = NEW.tenant_id AND id = NEW.journal_entry_id;
    SELECT COALESCE(SUM(amount) FILTER (WHERE side = 'debit'), 0),
           COALESCE(SUM(amount) FILTER (WHERE side = 'credit'), 0),
           COUNT(DISTINCT currency)
      INTO journal_debits, journal_credits, journal_currency_count
      FROM journal_lines
     WHERE tenant_id = NEW.tenant_id AND journal_entry_id = NEW.journal_entry_id;
    IF journal_status <> 'posted' OR journal_debits <> NEW.amount
       OR journal_credits <> NEW.amount OR journal_currency_count <> 1
       OR EXISTS (
            SELECT 1 FROM journal_lines
             WHERE tenant_id = NEW.tenant_id
               AND journal_entry_id = NEW.journal_entry_id
               AND currency <> NEW.currency
       ) THEN
        RAISE EXCEPTION 'Allocation requires a posted, balanced same-currency journal';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER payment_allocations_guard
BEFORE INSERT OR UPDATE OR DELETE ON payment_allocations
FOR EACH ROW EXECUTE FUNCTION guard_payment_allocation();

COMMIT;
