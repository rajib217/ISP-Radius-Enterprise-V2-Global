-- Controlled voiding of issued invoices before any settlement or adjustment.
BEGIN;

DO $$
DECLARE constraint_name TEXT;
BEGIN
    FOR constraint_name IN
        SELECT conname
          FROM pg_constraint
         WHERE conrelid = 'invoices'::regclass
           AND contype = 'c'
           AND pg_get_constraintdef(oid) ILIKE '%status%'
    LOOP
        EXECUTE format('ALTER TABLE invoices DROP CONSTRAINT %I', constraint_name);
    END LOOP;
END;
$$;

ALTER TABLE invoices
    ADD COLUMN voided_at TIMESTAMPTZ,
    ADD COLUMN voided_by UUID,
    ADD COLUMN void_reason VARCHAR(500),
    ADD COLUMN reversal_journal_entry_id UUID,
    ADD CONSTRAINT invoices_voided_by_fk
        FOREIGN KEY (tenant_id, voided_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    ADD CONSTRAINT invoices_void_reversal_fk
        FOREIGN KEY (tenant_id, reversal_journal_entry_id)
        REFERENCES journal_entries (tenant_id, id) ON DELETE RESTRICT,
    ADD CONSTRAINT invoices_status_v2_check
        CHECK (status IN ('draft', 'issued', 'void')),
    ADD CONSTRAINT invoices_state_consistency_v2_check CHECK (
        (
            status = 'draft' AND invoice_number IS NULL AND issue_date IS NULL
            AND issued_at IS NULL AND journal_entry_id IS NULL
            AND voided_at IS NULL AND voided_by IS NULL
            AND void_reason IS NULL AND reversal_journal_entry_id IS NULL
        ) OR (
            status = 'issued' AND invoice_number IS NOT NULL AND issue_date IS NOT NULL
            AND issued_at IS NOT NULL AND journal_entry_id IS NOT NULL
            AND voided_at IS NULL AND voided_by IS NULL
            AND void_reason IS NULL AND reversal_journal_entry_id IS NULL
        ) OR (
            status = 'void' AND invoice_number IS NOT NULL AND issue_date IS NOT NULL
            AND issued_at IS NOT NULL AND journal_entry_id IS NOT NULL
            AND voided_at IS NOT NULL AND voided_by IS NOT NULL
            AND length(btrim(void_reason)) BETWEEN 3 AND 500
            AND reversal_journal_entry_id IS NOT NULL
            AND reversal_journal_entry_id <> journal_entry_id
        )
    );

CREATE TABLE invoice_void_events (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    invoice_id UUID NOT NULL,
    original_journal_entry_id UUID NOT NULL,
    reversal_journal_entry_id UUID NOT NULL,
    voided_by UUID NOT NULL,
    voided_at TIMESTAMPTZ NOT NULL,
    reason VARCHAR(500) NOT NULL CHECK (length(btrim(reason)) BETWEEN 3 AND 500),
    idempotency_key VARCHAR(128) NOT NULL
        CHECK (length(btrim(idempotency_key)) BETWEEN 8 AND 128),
    request_digest CHAR(64) NOT NULL CHECK (request_digest ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, invoice_id),
    UNIQUE (tenant_id, idempotency_key),
    UNIQUE (tenant_id, reversal_journal_entry_id),
    FOREIGN KEY (tenant_id, invoice_id)
        REFERENCES invoices (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, original_journal_entry_id)
        REFERENCES journal_entries (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, reversal_journal_entry_id)
        REFERENCES journal_entries (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, voided_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT
);

CREATE INDEX invoice_void_events_invoice_idx
    ON invoice_void_events (tenant_id, invoice_id, voided_at DESC);

CREATE OR REPLACE FUNCTION guard_invoice_header() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    original_journal_status VARCHAR(16);
    reversal_journal_status VARCHAR(16);
    reversal_of_id UUID;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'draft' OR NEW.invoice_number IS NOT NULL
           OR NEW.issue_date IS NOT NULL OR NEW.issued_at IS NOT NULL
           OR NEW.journal_entry_id IS NOT NULL OR NEW.voided_at IS NOT NULL
           OR NEW.voided_by IS NOT NULL OR NEW.void_reason IS NOT NULL
           OR NEW.reversal_journal_entry_id IS NOT NULL THEN
            RAISE EXCEPTION 'Invoices must be created as drafts';
        END IF;
        RETURN NEW;
    END IF;

    IF TG_OP = 'DELETE' THEN
        IF OLD.status <> 'draft' THEN
            RAISE EXCEPTION 'Issued or void invoices cannot be deleted';
        END IF;
        RETURN OLD;
    END IF;

    IF OLD.status = 'draft' THEN
        IF NEW.id IS DISTINCT FROM OLD.id
           OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
           OR NEW.subscriber_id IS DISTINCT FROM OLD.subscriber_id
           OR NEW.created_by IS DISTINCT FROM OLD.created_by
           OR NEW.created_at IS DISTINCT FROM OLD.created_at
           OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
           OR NEW.request_digest IS DISTINCT FROM OLD.request_digest THEN
            RAISE EXCEPTION 'Invoice identity fields are immutable';
        END IF;
        IF NEW.status NOT IN ('draft', 'issued') THEN
            RAISE EXCEPTION 'Invalid draft invoice transition';
        END IF;
        RETURN NEW;
    END IF;

    IF OLD.status = 'issued' AND NEW.status = 'void' THEN
        IF NEW.id IS DISTINCT FROM OLD.id
           OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
           OR NEW.subscriber_id IS DISTINCT FROM OLD.subscriber_id
           OR NEW.invoice_number IS DISTINCT FROM OLD.invoice_number
           OR NEW.currency IS DISTINCT FROM OLD.currency
           OR NEW.customer_name_snapshot IS DISTINCT FROM OLD.customer_name_snapshot
           OR NEW.customer_username_snapshot IS DISTINCT FROM OLD.customer_username_snapshot
           OR NEW.issue_date IS DISTINCT FROM OLD.issue_date
           OR NEW.due_date IS DISTINCT FROM OLD.due_date
           OR NEW.service_period_start IS DISTINCT FROM OLD.service_period_start
           OR NEW.service_period_end IS DISTINCT FROM OLD.service_period_end
           OR NEW.subtotal IS DISTINCT FROM OLD.subtotal
           OR NEW.discount_total IS DISTINCT FROM OLD.discount_total
           OR NEW.tax_total IS DISTINCT FROM OLD.tax_total
           OR NEW.total IS DISTINCT FROM OLD.total
           OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
           OR NEW.request_digest IS DISTINCT FROM OLD.request_digest
           OR NEW.created_by IS DISTINCT FROM OLD.created_by
           OR NEW.created_at IS DISTINCT FROM OLD.created_at
           OR NEW.issued_at IS DISTINCT FROM OLD.issued_at
           OR NEW.journal_entry_id IS DISTINCT FROM OLD.journal_entry_id THEN
            RAISE EXCEPTION 'Issued invoice business fields are immutable';
        END IF;

        IF EXISTS (
            SELECT 1 FROM payment_allocations
             WHERE tenant_id = OLD.tenant_id AND invoice_id = OLD.id
        ) OR EXISTS (
            SELECT 1 FROM credit_notes
             WHERE tenant_id = OLD.tenant_id AND invoice_id = OLD.id
        ) OR EXISTS (
            SELECT 1 FROM debit_notes
             WHERE tenant_id = OLD.tenant_id AND invoice_id = OLD.id
        ) THEN
            RAISE EXCEPTION 'Invoice with settlement or adjustments cannot be voided';
        END IF;

        SELECT status INTO original_journal_status
          FROM journal_entries
         WHERE tenant_id = OLD.tenant_id AND id = OLD.journal_entry_id;
        SELECT status, reversal_of
          INTO reversal_journal_status, reversal_of_id
          FROM journal_entries
         WHERE tenant_id = OLD.tenant_id AND id = NEW.reversal_journal_entry_id;
        IF original_journal_status <> 'reversed'
           OR reversal_journal_status <> 'posted'
           OR reversal_of_id <> OLD.journal_entry_id THEN
            RAISE EXCEPTION 'Invoice void requires its exact posted journal reversal';
        END IF;
        RETURN NEW;
    END IF;

    RAISE EXCEPTION 'Issued or void invoices are immutable except for controlled voiding';
END;
$$;

CREATE FUNCTION guard_invoice_void_event() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE invoice_row invoices%ROWTYPE;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Invoice void history is append-only';
    END IF;
    SELECT * INTO invoice_row
      FROM invoices
     WHERE tenant_id = NEW.tenant_id AND id = NEW.invoice_id;
    IF invoice_row.status <> 'void'
       OR invoice_row.voided_at <> NEW.voided_at
       OR invoice_row.voided_by <> NEW.voided_by
       OR invoice_row.void_reason <> NEW.reason
       OR invoice_row.journal_entry_id <> NEW.original_journal_entry_id
       OR invoice_row.reversal_journal_entry_id <> NEW.reversal_journal_entry_id THEN
        RAISE EXCEPTION 'Invoice void event must match the voided invoice snapshot';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER invoice_void_events_guard
BEFORE INSERT OR UPDATE OR DELETE ON invoice_void_events
FOR EACH ROW EXECUTE FUNCTION guard_invoice_void_event();

COMMIT;
