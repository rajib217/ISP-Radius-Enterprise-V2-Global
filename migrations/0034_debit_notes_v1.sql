-- Immutable tenant-scoped debit notes and adjustment-aware receivable balances.
BEGIN;

CREATE TABLE debit_note_number_counters (
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    numbering_year SMALLINT NOT NULL CHECK (numbering_year BETWEEN 2000 AND 9999),
    next_value BIGINT NOT NULL DEFAULT 1 CHECK (next_value > 0),
    PRIMARY KEY (tenant_id, numbering_year)
);

CREATE TABLE debit_notes (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    invoice_id UUID NOT NULL,
    debit_note_number VARCHAR(40) NOT NULL,
    amount NUMERIC(19,4) NOT NULL CHECK (amount > 0),
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    reason VARCHAR(500) NOT NULL CHECK (length(btrim(reason)) BETWEEN 3 AND 500),
    idempotency_key VARCHAR(128) NOT NULL
        CHECK (length(btrim(idempotency_key)) BETWEEN 8 AND 128),
    request_digest CHAR(64) NOT NULL CHECK (request_digest ~ '^[0-9a-f]{64}$'),
    created_by UUID NOT NULL,
    issued_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    journal_entry_id UUID NOT NULL,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, debit_note_number),
    UNIQUE (tenant_id, idempotency_key),
    UNIQUE (tenant_id, journal_entry_id),
    FOREIGN KEY (tenant_id, invoice_id)
        REFERENCES invoices (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, journal_entry_id)
        REFERENCES journal_entries (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (created_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, created_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT
);

CREATE INDEX debit_notes_invoice_issued_idx
    ON debit_notes (tenant_id, invoice_id, issued_at DESC, id);

CREATE FUNCTION guard_debit_note_insert() RETURNS TRIGGER
LANGUAGE plpgsql AS $debit_note_guard$
DECLARE
    invoice_currency CHAR(3);
    invoice_status VARCHAR(16);
    invoice_tax_total NUMERIC(19,4);
    invoice_issued_at TIMESTAMPTZ;
    journal_status VARCHAR(16);
    journal_reference VARCHAR(96);
    journal_debit NUMERIC(19,4);
    journal_currency_count BIGINT;
BEGIN
    SELECT currency, status, tax_total, issued_at
      INTO invoice_currency, invoice_status, invoice_tax_total, invoice_issued_at
      FROM invoices
     WHERE tenant_id = NEW.tenant_id AND id = NEW.invoice_id
     FOR UPDATE;

    IF invoice_currency IS NULL OR invoice_status <> 'issued' THEN
        RAISE EXCEPTION 'Debit notes require an issued invoice';
    END IF;
    IF invoice_tax_total <> 0 THEN
        RAISE EXCEPTION 'Debit notes currently require a tax-free invoice';
    END IF;
    IF NEW.currency <> invoice_currency OR NEW.issued_at < invoice_issued_at THEN
        RAISE EXCEPTION 'Debit note currency or issue timestamp is invalid';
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
       OR journal_reference <> ('DN-' || NEW.id::text)
       OR journal_debit <> NEW.amount
       OR journal_currency_count <> 1
       OR NOT EXISTS (
            SELECT 1
              FROM invoices invoice
              JOIN journal_entries source_journal
                ON source_journal.tenant_id = invoice.tenant_id
               AND source_journal.id = invoice.journal_entry_id
               AND source_journal.status = 'posted'
              JOIN journal_lines source_debit
                ON source_debit.tenant_id = invoice.tenant_id
               AND source_debit.journal_entry_id = invoice.journal_entry_id
               AND source_debit.side = 'debit'
               AND source_debit.amount = invoice.total
               AND source_debit.currency = invoice.currency
              JOIN chart_of_accounts receivable
                ON receivable.tenant_id = invoice.tenant_id
               AND receivable.id = source_debit.account_id
               AND receivable.currency = invoice.currency
              JOIN journal_lines source_credit
                ON source_credit.tenant_id = invoice.tenant_id
               AND source_credit.journal_entry_id = invoice.journal_entry_id
               AND source_credit.side = 'credit'
               AND source_credit.amount = invoice.total
               AND source_credit.currency = invoice.currency
              JOIN chart_of_accounts revenue
                ON revenue.tenant_id = invoice.tenant_id
               AND revenue.id = source_credit.account_id
               AND revenue.currency = invoice.currency
              JOIN journal_lines debit_note_debit
                ON debit_note_debit.tenant_id = NEW.tenant_id
               AND debit_note_debit.journal_entry_id = NEW.journal_entry_id
               AND debit_note_debit.side = 'debit'
               AND debit_note_debit.account_id = source_debit.account_id
              JOIN journal_lines debit_note_credit
                ON debit_note_credit.tenant_id = NEW.tenant_id
               AND debit_note_credit.journal_entry_id = NEW.journal_entry_id
               AND debit_note_credit.side = 'credit'
               AND debit_note_credit.account_id = source_credit.account_id
             WHERE invoice.tenant_id = NEW.tenant_id
               AND invoice.id = NEW.invoice_id
               AND invoice.currency = NEW.currency
               AND invoice.tax_total = 0
               AND receivable.account_type = 'asset' AND receivable.is_active
               AND revenue.account_type = 'revenue' AND revenue.is_active
               AND debit_note_debit.amount = NEW.amount
               AND debit_note_credit.amount = NEW.amount
       )
       OR EXISTS (
            SELECT 1 FROM journal_lines
             WHERE tenant_id = NEW.tenant_id
               AND journal_entry_id = NEW.journal_entry_id
               AND currency <> NEW.currency
       ) THEN
        RAISE EXCEPTION 'Debit note must reference its posted, balanced source-account journal';
    END IF;
    RETURN NEW;
END;
$debit_note_guard$;

CREATE TRIGGER debit_notes_insert_guard
BEFORE INSERT ON debit_notes
FOR EACH ROW EXECUTE FUNCTION guard_debit_note_insert();

CREATE FUNCTION prevent_debit_note_history_mutation() RETURNS TRIGGER
LANGUAGE plpgsql AS $debit_note_immutable$
BEGIN
    RAISE EXCEPTION 'Debit note history is append-only';
END;
$debit_note_immutable$;

CREATE TRIGGER debit_notes_append_only
BEFORE UPDATE OR DELETE ON debit_notes
FOR EACH ROW EXECUTE FUNCTION prevent_debit_note_history_mutation();

-- Credit-note capacity includes previously issued debit notes.
CREATE OR REPLACE FUNCTION guard_credit_note_insert() RETURNS TRIGGER
LANGUAGE plpgsql AS $credit_note_guard_v2$
DECLARE
    invoice_total NUMERIC(19,4);
    invoice_currency CHAR(3);
    invoice_status VARCHAR(16);
    invoice_tax_total NUMERIC(19,4);
    invoice_issued_at TIMESTAMPTZ;
    net_allocated NUMERIC(19,4);
    total_credited NUMERIC(19,4);
    total_debited NUMERIC(19,4);
    journal_status VARCHAR(16);
    journal_reference VARCHAR(96);
    journal_debit NUMERIC(19,4);
    journal_currency_count BIGINT;
BEGIN
    SELECT total, currency, status, tax_total, issued_at
      INTO invoice_total, invoice_currency, invoice_status, invoice_tax_total, invoice_issued_at
      FROM invoices
     WHERE tenant_id = NEW.tenant_id AND id = NEW.invoice_id
     FOR UPDATE;

    IF invoice_total IS NULL OR invoice_status <> 'issued' THEN
        RAISE EXCEPTION 'Credit notes require an issued invoice';
    END IF;
    IF invoice_tax_total <> 0 THEN
        RAISE EXCEPTION 'Credit notes currently require a tax-free invoice';
    END IF;
    IF NEW.currency <> invoice_currency OR NEW.issued_at < invoice_issued_at THEN
        RAISE EXCEPTION 'Credit note currency or issue timestamp is invalid';
    END IF;

    SELECT
        COALESCE((
            SELECT SUM(a.amount) FROM payment_allocations a
             WHERE a.tenant_id = NEW.tenant_id AND a.invoice_id = NEW.invoice_id
        ), 0) - COALESCE((
            SELECT SUM(r.amount)
              FROM payment_allocation_reversals r
              JOIN payment_allocations a
                ON a.tenant_id = r.tenant_id AND a.id = r.allocation_id
             WHERE a.tenant_id = NEW.tenant_id AND a.invoice_id = NEW.invoice_id
        ), 0)
      INTO net_allocated;
    SELECT COALESCE(SUM(amount), 0)
      INTO total_credited
      FROM credit_notes
     WHERE tenant_id = NEW.tenant_id AND invoice_id = NEW.invoice_id;
    SELECT COALESCE(SUM(amount), 0)
      INTO total_debited
      FROM debit_notes
     WHERE tenant_id = NEW.tenant_id AND invoice_id = NEW.invoice_id;

    IF NEW.amount > invoice_total + total_debited - net_allocated - total_credited THEN
        RAISE EXCEPTION 'Credit note exceeds invoice outstanding amount';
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
       OR journal_reference <> ('CN-' || NEW.id::text)
       OR journal_debit <> NEW.amount
       OR journal_currency_count <> 1
       OR NOT EXISTS (
            SELECT 1
              FROM invoices invoice
              JOIN journal_entries source_journal
                ON source_journal.tenant_id = invoice.tenant_id
               AND source_journal.id = invoice.journal_entry_id
               AND source_journal.status = 'posted'
              JOIN journal_lines source_debit
                ON source_debit.tenant_id = invoice.tenant_id
               AND source_debit.journal_entry_id = invoice.journal_entry_id
               AND source_debit.side = 'debit'
               AND source_debit.amount = invoice.total
               AND source_debit.currency = invoice.currency
              JOIN chart_of_accounts receivable
                ON receivable.tenant_id = invoice.tenant_id
               AND receivable.id = source_debit.account_id
               AND receivable.currency = invoice.currency
              JOIN journal_lines source_credit
                ON source_credit.tenant_id = invoice.tenant_id
               AND source_credit.journal_entry_id = invoice.journal_entry_id
               AND source_credit.side = 'credit'
               AND source_credit.amount = invoice.total
               AND source_credit.currency = invoice.currency
              JOIN chart_of_accounts revenue
                ON revenue.tenant_id = invoice.tenant_id
               AND revenue.id = source_credit.account_id
               AND revenue.currency = invoice.currency
              JOIN journal_lines credit_note_debit
                ON credit_note_debit.tenant_id = NEW.tenant_id
               AND credit_note_debit.journal_entry_id = NEW.journal_entry_id
               AND credit_note_debit.side = 'debit'
               AND credit_note_debit.account_id = source_credit.account_id
              JOIN journal_lines credit_note_credit
                ON credit_note_credit.tenant_id = NEW.tenant_id
               AND credit_note_credit.journal_entry_id = NEW.journal_entry_id
               AND credit_note_credit.side = 'credit'
               AND credit_note_credit.account_id = source_debit.account_id
             WHERE invoice.tenant_id = NEW.tenant_id
               AND invoice.id = NEW.invoice_id
               AND invoice.currency = NEW.currency
               AND invoice.tax_total = 0
               AND receivable.account_type = 'asset' AND receivable.is_active
               AND revenue.account_type = 'revenue' AND revenue.is_active
               AND credit_note_debit.amount = NEW.amount
               AND credit_note_credit.amount = NEW.amount
       )
       OR EXISTS (
            SELECT 1 FROM journal_lines
             WHERE tenant_id = NEW.tenant_id
               AND journal_entry_id = NEW.journal_entry_id
               AND currency <> NEW.currency
       ) THEN
        RAISE EXCEPTION 'Credit note must reference its posted, balanced source-account journal';
    END IF;
    RETURN NEW;
END;
$credit_note_guard_v2$;

-- Allocation capacity includes both credit and debit notes.
CREATE OR REPLACE FUNCTION guard_payment_allocation_credit_note_balance() RETURNS TRIGGER
LANGUAGE plpgsql AS $allocation_credit_note_guard_v2$
DECLARE
    invoice_total NUMERIC(19,4);
    net_allocated NUMERIC(19,4);
    total_credited NUMERIC(19,4);
    total_debited NUMERIC(19,4);
BEGIN
    SELECT total INTO invoice_total
      FROM invoices
     WHERE tenant_id = NEW.tenant_id AND id = NEW.invoice_id
     FOR UPDATE;
    IF invoice_total IS NULL THEN
        RAISE EXCEPTION 'Invoice not found for allocation';
    END IF;

    SELECT
        COALESCE((
            SELECT SUM(a.amount) FROM payment_allocations a
             WHERE a.tenant_id = NEW.tenant_id AND a.invoice_id = NEW.invoice_id
        ), 0) - COALESCE((
            SELECT SUM(r.amount)
              FROM payment_allocation_reversals r
              JOIN payment_allocations a
                ON a.tenant_id = r.tenant_id AND a.id = r.allocation_id
             WHERE a.tenant_id = NEW.tenant_id AND a.invoice_id = NEW.invoice_id
        ), 0)
      INTO net_allocated;
    SELECT COALESCE(SUM(amount), 0)
      INTO total_credited
      FROM credit_notes
     WHERE tenant_id = NEW.tenant_id AND invoice_id = NEW.invoice_id;
    SELECT COALESCE(SUM(amount), 0)
      INTO total_debited
      FROM debit_notes
     WHERE tenant_id = NEW.tenant_id AND invoice_id = NEW.invoice_id;

    IF NEW.amount > invoice_total + total_debited - net_allocated - total_credited THEN
        RAISE EXCEPTION 'Payment allocation exceeds invoice outstanding after adjustments';
    END IF;
    RETURN NEW;
END;
$allocation_credit_note_guard_v2$;

COMMIT;
