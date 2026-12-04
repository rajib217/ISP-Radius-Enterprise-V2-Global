-- Explicit payment-to-invoice allocations and compensating allocation reversals.
BEGIN;

CREATE TABLE payment_allocations (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    payment_id UUID NOT NULL,
    invoice_id UUID NOT NULL,
    amount NUMERIC(19,4) NOT NULL CHECK (amount > 0),
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}'),
    reason VARCHAR(500) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_digest CHAR(64) NOT NULL CHECK (request_digest ~ '^[0-9a-f]{64}'),
    created_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    journal_entry_id UUID NOT NULL,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, idempotency_key),
    UNIQUE (tenant_id, journal_entry_id),
    FOREIGN KEY (tenant_id, payment_id)
        REFERENCES payments (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, invoice_id)
        REFERENCES invoices (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, journal_entry_id)
        REFERENCES journal_entries (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (created_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, created_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT
);

CREATE TABLE payment_allocation_reversals (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    allocation_id UUID NOT NULL,
    amount NUMERIC(19,4) NOT NULL CHECK (amount > 0),
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}'),
    reason VARCHAR(500) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_digest CHAR(64) NOT NULL CHECK (request_digest ~ '^[0-9a-f]{64}'),
    created_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    journal_entry_id UUID NOT NULL,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, idempotency_key),
    UNIQUE (tenant_id, journal_entry_id),
    FOREIGN KEY (tenant_id, allocation_id)
        REFERENCES payment_allocations (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, journal_entry_id)
        REFERENCES journal_entries (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (created_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, created_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT
);

CREATE INDEX payment_allocations_payment_idx
    ON payment_allocations (tenant_id, payment_id, created_at);
CREATE INDEX payment_allocations_invoice_idx
    ON payment_allocations (tenant_id, invoice_id, created_at);
CREATE INDEX payment_allocation_reversals_allocation_idx
    ON payment_allocation_reversals (tenant_id, allocation_id, created_at);

CREATE FUNCTION guard_payment_allocation_insert() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    payment_subscriber UUID;
    payment_amount NUMERIC(19,4);
    payment_currency CHAR(3);
    invoice_subscriber UUID;
    invoice_status VARCHAR(16);
    invoice_total NUMERIC(19,4);
    invoice_currency CHAR(3);
    payment_allocated NUMERIC(19,4);
    invoice_allocated NUMERIC(19,4);
    journal_status VARCHAR(16);
    journal_reference VARCHAR(96);
    journal_debit NUMERIC(19,4);
    journal_currency_count BIGINT;
BEGIN
    SELECT subscriber_id, amount, currency
      INTO payment_subscriber, payment_amount, payment_currency
      FROM payments
     WHERE tenant_id = NEW.tenant_id AND id = NEW.payment_id
     FOR UPDATE;
    SELECT subscriber_id, status, total, currency
      INTO invoice_subscriber, invoice_status, invoice_total, invoice_currency
      FROM invoices
     WHERE tenant_id = NEW.tenant_id AND id = NEW.invoice_id
     FOR UPDATE;

    IF payment_subscriber IS NULL OR invoice_subscriber IS NULL
       OR payment_subscriber <> invoice_subscriber THEN
        RAISE EXCEPTION 'Payment and invoice must belong to the same tenant subscriber';
    END IF;
    IF invoice_status <> 'issued' THEN
        RAISE EXCEPTION 'Only issued invoices can receive payment allocations';
    END IF;
    IF payment_currency <> invoice_currency OR NEW.currency <> payment_currency THEN
        RAISE EXCEPTION 'Payment allocation currency must match payment and invoice';
    END IF;

    SELECT
        COALESCE((
            SELECT SUM(pa.amount) FROM payment_allocations pa
             WHERE pa.tenant_id = NEW.tenant_id AND pa.payment_id = NEW.payment_id
        ), 0) - COALESCE((
            SELECT SUM(r.amount)
              FROM payment_allocation_reversals r
              JOIN payment_allocations pa
                ON pa.tenant_id = r.tenant_id AND pa.id = r.allocation_id
             WHERE pa.tenant_id = NEW.tenant_id AND pa.payment_id = NEW.payment_id
        ), 0)
      INTO payment_allocated;
    SELECT
        COALESCE((
            SELECT SUM(pa.amount) FROM payment_allocations pa
             WHERE pa.tenant_id = NEW.tenant_id AND pa.invoice_id = NEW.invoice_id
        ), 0) - COALESCE((
            SELECT SUM(r.amount)
              FROM payment_allocation_reversals r
              JOIN payment_allocations pa
                ON pa.tenant_id = r.tenant_id AND pa.id = r.allocation_id
             WHERE pa.tenant_id = NEW.tenant_id AND pa.invoice_id = NEW.invoice_id
        ), 0)
      INTO invoice_allocated;
    IF NEW.amount > payment_amount - payment_allocated THEN
        RAISE EXCEPTION 'Payment allocation exceeds available customer credit';
    END IF;
    IF NEW.amount > invoice_total - invoice_allocated THEN
        RAISE EXCEPTION 'Payment allocation exceeds invoice outstanding amount';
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
       OR journal_reference <> ('ALLOC-' || NEW.id::text)
       OR journal_debit <> NEW.amount
       OR journal_currency_count <> 1
       OR NOT EXISTS (
            SELECT 1
              FROM payments payment
              JOIN journal_entries payment_journal
                ON payment_journal.tenant_id = payment.tenant_id
               AND payment_journal.id = payment.journal_entry_id
               AND payment_journal.status = 'posted'
              JOIN journal_lines source_credit
                ON source_credit.tenant_id = payment.tenant_id
               AND source_credit.journal_entry_id = payment.journal_entry_id
               AND source_credit.side = 'credit'
               AND source_credit.amount = payment.amount
               AND source_credit.currency = payment.currency
              JOIN chart_of_accounts credit
                ON credit.tenant_id = payment.tenant_id
               AND credit.id = source_credit.account_id
               AND credit.currency = payment.currency
              JOIN invoices invoice
                ON invoice.tenant_id = payment.tenant_id
               AND invoice.id = NEW.invoice_id
              JOIN journal_entries invoice_journal
                ON invoice_journal.tenant_id = invoice.tenant_id
               AND invoice_journal.id = invoice.journal_entry_id
               AND invoice_journal.status = 'posted'
              JOIN journal_lines source_receivable
                ON source_receivable.tenant_id = invoice.tenant_id
               AND source_receivable.journal_entry_id = invoice.journal_entry_id
               AND source_receivable.side = 'debit'
               AND source_receivable.amount = invoice.total
               AND source_receivable.currency = invoice.currency
              JOIN chart_of_accounts receivable
                ON receivable.tenant_id = invoice.tenant_id
               AND receivable.id = source_receivable.account_id
               AND receivable.currency = invoice.currency
              JOIN journal_lines debit_line
                ON debit_line.tenant_id = NEW.tenant_id
               AND debit_line.journal_entry_id = NEW.journal_entry_id
               AND debit_line.side = 'debit'
               AND debit_line.account_id = source_credit.account_id
              JOIN journal_lines credit_line
                ON credit_line.tenant_id = NEW.tenant_id
               AND credit_line.journal_entry_id = NEW.journal_entry_id
               AND credit_line.side = 'credit'
               AND credit_line.account_id = source_receivable.account_id
             WHERE payment.tenant_id = NEW.tenant_id
               AND payment.id = NEW.payment_id
               AND invoice.id = NEW.invoice_id
               AND payment.currency = NEW.currency
               AND invoice.currency = NEW.currency
               AND credit.account_type = 'liability' AND credit.is_active
               AND receivable.account_type = 'asset' AND receivable.is_active
               AND debit_line.amount = NEW.amount
               AND credit_line.amount = NEW.amount
       )
       OR EXISTS (
            SELECT 1 FROM journal_lines
             WHERE tenant_id = NEW.tenant_id
               AND journal_entry_id = NEW.journal_entry_id
               AND currency <> NEW.currency
       ) THEN
        RAISE EXCEPTION 'Allocation must reference its posted, balanced journal';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER payment_allocations_insert_guard
BEFORE INSERT ON payment_allocations
FOR EACH ROW EXECUTE FUNCTION guard_payment_allocation_insert();

CREATE FUNCTION guard_payment_allocation_reversal_insert() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    payment_id_value UUID;
    invoice_id_value UUID;
    allocation_amount NUMERIC(19,4);
    allocation_currency CHAR(3);
    payment_currency CHAR(3);
    payment_channel VARCHAR(32);
    invoice_currency CHAR(3);
    reversed_amount NUMERIC(19,4);
    journal_status VARCHAR(16);
    journal_reference VARCHAR(96);
    journal_debit NUMERIC(19,4);
    journal_currency_count BIGINT;
BEGIN
    SELECT payment_id, invoice_id
      INTO payment_id_value, invoice_id_value
      FROM payment_allocations
     WHERE tenant_id = NEW.tenant_id AND id = NEW.allocation_id;
    IF payment_id_value IS NULL OR invoice_id_value IS NULL THEN
        RAISE EXCEPTION 'Payment allocation not found';
    END IF;
    SELECT currency INTO payment_currency
      FROM payments
     WHERE tenant_id = NEW.tenant_id AND id = payment_id_value
     FOR UPDATE;
    SELECT currency INTO invoice_currency
      FROM invoices
     WHERE tenant_id = NEW.tenant_id AND id = invoice_id_value
     FOR UPDATE;
    SELECT amount, currency INTO allocation_amount, allocation_currency
      FROM payment_allocations
     WHERE tenant_id = NEW.tenant_id AND id = NEW.allocation_id
     FOR UPDATE;

    SELECT COALESCE(SUM(amount), 0)
      INTO reversed_amount
      FROM payment_allocation_reversals
     WHERE tenant_id = NEW.tenant_id AND allocation_id = NEW.allocation_id;
    IF NEW.currency <> allocation_currency OR NEW.currency <> payment_currency
       OR NEW.currency <> invoice_currency THEN
        RAISE EXCEPTION 'Allocation reversal currency mismatch';
    END IF;
    IF NEW.amount > allocation_amount - reversed_amount THEN
        RAISE EXCEPTION 'Allocation reversal exceeds remaining allocated amount';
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
       OR journal_reference <> ('ALLOCREV-' || NEW.id::text)
       OR journal_debit <> NEW.amount
       OR journal_currency_count <> 1
       OR NOT EXISTS (
            SELECT 1
              FROM payment_allocations allocation
              JOIN payments payment
                ON payment.tenant_id = allocation.tenant_id
               AND payment.id = allocation.payment_id
              JOIN journal_entries payment_journal
                ON payment_journal.tenant_id = payment.tenant_id
               AND payment_journal.id = payment.journal_entry_id
               AND payment_journal.status = 'posted'
              JOIN journal_lines source_credit
                ON source_credit.tenant_id = payment.tenant_id
               AND source_credit.journal_entry_id = payment.journal_entry_id
               AND source_credit.side = 'credit'
               AND source_credit.amount = payment.amount
               AND source_credit.currency = payment.currency
              JOIN chart_of_accounts credit
                ON credit.tenant_id = payment.tenant_id
               AND credit.id = source_credit.account_id
               AND credit.currency = payment.currency
              JOIN invoices invoice
                ON invoice.tenant_id = allocation.tenant_id
               AND invoice.id = allocation.invoice_id
              JOIN journal_entries invoice_journal
                ON invoice_journal.tenant_id = invoice.tenant_id
               AND invoice_journal.id = invoice.journal_entry_id
               AND invoice_journal.status = 'posted'
              JOIN journal_lines source_receivable
                ON source_receivable.tenant_id = invoice.tenant_id
               AND source_receivable.journal_entry_id = invoice.journal_entry_id
               AND source_receivable.side = 'debit'
               AND source_receivable.amount = invoice.total
               AND source_receivable.currency = invoice.currency
              JOIN chart_of_accounts receivable
                ON receivable.tenant_id = invoice.tenant_id
               AND receivable.id = source_receivable.account_id
               AND receivable.currency = invoice.currency
              JOIN journal_lines debit_line
                ON debit_line.tenant_id = NEW.tenant_id
               AND debit_line.journal_entry_id = NEW.journal_entry_id
               AND debit_line.side = 'debit'
               AND debit_line.account_id = source_receivable.account_id
              JOIN journal_lines credit_line
                ON credit_line.tenant_id = NEW.tenant_id
               AND credit_line.journal_entry_id = NEW.journal_entry_id
               AND credit_line.side = 'credit'
               AND credit_line.account_id = source_credit.account_id
             WHERE allocation.tenant_id = NEW.tenant_id
               AND allocation.id = NEW.allocation_id
               AND payment.currency = NEW.currency
               AND invoice.currency = NEW.currency
               AND credit.account_type = 'liability' AND credit.is_active
               AND receivable.account_type = 'asset' AND receivable.is_active
               AND debit_line.amount = NEW.amount
               AND credit_line.amount = NEW.amount
       )
       OR EXISTS (
            SELECT 1 FROM journal_lines
             WHERE tenant_id = NEW.tenant_id
               AND journal_entry_id = NEW.journal_entry_id
               AND currency <> NEW.currency
       ) THEN
        RAISE EXCEPTION 'Allocation reversal must reference its posted, balanced journal';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER payment_allocation_reversals_insert_guard
BEFORE INSERT ON payment_allocation_reversals
FOR EACH ROW EXECUTE FUNCTION guard_payment_allocation_reversal_insert();

CREATE FUNCTION prevent_payment_allocation_history_mutation() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Payment allocation history is append-only';
END;
$$;

CREATE TRIGGER payment_allocations_append_only
BEFORE UPDATE OR DELETE ON payment_allocations
FOR EACH ROW EXECUTE FUNCTION prevent_payment_allocation_history_mutation();

CREATE TRIGGER payment_allocation_reversals_append_only
BEFORE UPDATE OR DELETE ON payment_allocation_reversals
FOR EACH ROW EXECUTE FUNCTION prevent_payment_allocation_history_mutation();

COMMIT;
