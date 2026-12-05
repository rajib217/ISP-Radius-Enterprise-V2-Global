-- Canonical CSV bank-statement import and immutable reconciliation match history.
BEGIN;

CREATE TABLE bank_statement_batches (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    account_id UUID NOT NULL,
    source_file_name VARCHAR(255) NOT NULL
        CHECK (length(btrim(source_file_name)) BETWEEN 1 AND 255),
    file_digest CHAR(64) NOT NULL CHECK (file_digest ~ '^[0-9a-f]{64}$'),
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    line_count INTEGER NOT NULL CHECK (line_count BETWEEN 1 AND 10000),
    credit_total NUMERIC(19,4) NOT NULL DEFAULT 0 CHECK (credit_total >= 0),
    debit_total NUMERIC(19,4) NOT NULL DEFAULT 0 CHECK (debit_total >= 0),
    status VARCHAR(16) NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'reconciled')),
    imported_by UUID NOT NULL,
    imported_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    reconciled_by UUID,
    reconciled_at TIMESTAMPTZ,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, account_id, file_digest),
    FOREIGN KEY (tenant_id, account_id)
        REFERENCES chart_of_accounts (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (imported_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, imported_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (reconciled_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, reconciled_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    CHECK (period_start <= period_end),
    CHECK (
        (status = 'open' AND reconciled_by IS NULL AND reconciled_at IS NULL)
        OR
        (status = 'reconciled' AND reconciled_by IS NOT NULL AND reconciled_at IS NOT NULL)
    )
);

CREATE INDEX bank_statement_batches_account_idx
    ON bank_statement_batches (tenant_id, account_id, period_start DESC, imported_at DESC);

CREATE TABLE bank_statement_lines (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    batch_id UUID NOT NULL,
    line_number INTEGER NOT NULL CHECK (line_number BETWEEN 1 AND 10000),
    transaction_date DATE NOT NULL,
    direction VARCHAR(8) NOT NULL CHECK (direction IN ('credit', 'debit')),
    amount NUMERIC(19,4) NOT NULL CHECK (amount > 0),
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    reference VARCHAR(160),
    external_transaction_id VARCHAR(160),
    description VARCHAR(500),
    line_digest CHAR(64) NOT NULL CHECK (line_digest ~ '^[0-9a-f]{64}$'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, batch_id, line_number),
    UNIQUE (tenant_id, batch_id, line_digest),
    FOREIGN KEY (tenant_id, batch_id)
        REFERENCES bank_statement_batches (tenant_id, id) ON DELETE RESTRICT,
    CHECK (
        (reference IS NOT NULL AND length(btrim(reference)) BETWEEN 1 AND 160)
        OR
        (external_transaction_id IS NOT NULL
         AND length(btrim(external_transaction_id)) BETWEEN 1 AND 160)
    )
);

CREATE UNIQUE INDEX bank_statement_line_external_id_unique
    ON bank_statement_lines (tenant_id, batch_id, external_transaction_id)
    WHERE external_transaction_id IS NOT NULL;

CREATE INDEX bank_statement_lines_batch_date_idx
    ON bank_statement_lines (tenant_id, batch_id, transaction_date, line_number);

CREATE TABLE bank_statement_line_matches (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    statement_line_id UUID NOT NULL,
    source_type VARCHAR(16) NOT NULL CHECK (source_type IN ('payment', 'refund')),
    payment_id UUID,
    refund_id UUID,
    match_method VARCHAR(16) NOT NULL CHECK (match_method IN ('manual', 'automatic')),
    match_reason VARCHAR(500) NOT NULL
        CHECK (length(btrim(match_reason)) BETWEEN 3 AND 500),
    matched_by UUID NOT NULL,
    matched_at TIMESTAMPTZ NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'matched'
        CHECK (status IN ('matched', 'unmatched')),
    unmatched_by UUID,
    unmatched_at TIMESTAMPTZ,
    unmatch_reason VARCHAR(500),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, statement_line_id)
        REFERENCES bank_statement_lines (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, payment_id)
        REFERENCES payments (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, refund_id)
        REFERENCES payment_refunds (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (matched_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, matched_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (unmatched_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, unmatched_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    CHECK (
        (source_type = 'payment' AND payment_id IS NOT NULL AND refund_id IS NULL)
        OR
        (source_type = 'refund' AND refund_id IS NOT NULL AND payment_id IS NULL)
    ),
    CHECK (
        (status = 'matched' AND unmatched_by IS NULL AND unmatched_at IS NULL
         AND unmatch_reason IS NULL)
        OR
        (status = 'unmatched' AND unmatched_by IS NOT NULL AND unmatched_at IS NOT NULL
         AND unmatch_reason IS NOT NULL
         AND length(btrim(unmatch_reason)) BETWEEN 3 AND 500)
    )
);

CREATE UNIQUE INDEX bank_statement_line_active_match_unique
    ON bank_statement_line_matches (tenant_id, statement_line_id)
    WHERE status = 'matched';
CREATE UNIQUE INDEX bank_statement_payment_active_match_unique
    ON bank_statement_line_matches (tenant_id, payment_id)
    WHERE status = 'matched' AND source_type = 'payment';
CREATE UNIQUE INDEX bank_statement_refund_active_match_unique
    ON bank_statement_line_matches (tenant_id, refund_id)
    WHERE status = 'matched' AND source_type = 'refund';

CREATE TABLE bank_statement_match_events (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    statement_line_id UUID NOT NULL,
    match_id UUID NOT NULL,
    event_type VARCHAR(16) NOT NULL CHECK (event_type IN ('matched', 'unmatched')),
    source_type VARCHAR(16) NOT NULL CHECK (source_type IN ('payment', 'refund')),
    payment_id UUID,
    refund_id UUID,
    actor_user_id UUID NOT NULL,
    reason VARCHAR(500) NOT NULL CHECK (length(btrim(reason)) BETWEEN 3 AND 500),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, statement_line_id)
        REFERENCES bank_statement_lines (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, match_id)
        REFERENCES bank_statement_line_matches (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (actor_user_id)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, actor_user_id)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    CHECK (
        (source_type = 'payment' AND payment_id IS NOT NULL AND refund_id IS NULL)
        OR
        (source_type = 'refund' AND refund_id IS NOT NULL AND payment_id IS NULL)
    )
);

CREATE INDEX bank_statement_match_events_line_idx
    ON bank_statement_match_events (tenant_id, statement_line_id, created_at, id);

CREATE FUNCTION guard_bank_statement_batch_insert() RETURNS TRIGGER
LANGUAGE plpgsql AS $statement_batch_guard$
DECLARE
    account_currency CHAR(3);
    account_type_value VARCHAR(16);
    account_active BOOLEAN;
BEGIN
    SELECT currency, chart_of_accounts.account_type, is_active
      INTO account_currency, account_type_value, account_active
      FROM chart_of_accounts
     WHERE tenant_id = NEW.tenant_id AND id = NEW.account_id;
    IF account_currency IS NULL OR account_currency <> NEW.currency
       OR account_type_value <> 'asset' OR NOT account_active THEN
        RAISE EXCEPTION 'Statement account must be an active asset account in the batch currency';
    END IF;
    RETURN NEW;
END;
$statement_batch_guard$;

CREATE TRIGGER bank_statement_batches_insert_guard
BEFORE INSERT ON bank_statement_batches
FOR EACH ROW EXECUTE FUNCTION guard_bank_statement_batch_insert();

CREATE FUNCTION guard_bank_statement_batch_update() RETURNS TRIGGER
LANGUAGE plpgsql AS $statement_batch_update_guard$
BEGIN
    IF OLD.status <> 'open' OR NEW.status <> 'reconciled'
       OR NEW.id <> OLD.id OR NEW.tenant_id <> OLD.tenant_id
       OR NEW.account_id <> OLD.account_id
       OR NEW.source_file_name <> OLD.source_file_name
       OR NEW.file_digest <> OLD.file_digest
       OR NEW.currency <> OLD.currency
       OR NEW.period_start <> OLD.period_start OR NEW.period_end <> OLD.period_end
       OR NEW.line_count <> OLD.line_count
       OR NEW.credit_total <> OLD.credit_total OR NEW.debit_total <> OLD.debit_total
       OR NEW.imported_by <> OLD.imported_by OR NEW.imported_at <> OLD.imported_at
       OR NEW.reconciled_by IS NULL OR NEW.reconciled_at IS NULL
       OR NEW.reconciled_at < OLD.imported_at THEN
        RAISE EXCEPTION 'Statement batch metadata is immutable and may only be reconciled once';
    END IF;
    IF (SELECT COUNT(*) FROM bank_statement_lines line
         WHERE line.tenant_id = OLD.tenant_id AND line.batch_id = OLD.id) <> OLD.line_count
       OR (SELECT COALESCE(SUM(amount) FILTER (WHERE direction = 'credit'), 0)
             FROM bank_statement_lines
            WHERE tenant_id = OLD.tenant_id AND batch_id = OLD.id) <> OLD.credit_total
       OR (SELECT COALESCE(SUM(amount) FILTER (WHERE direction = 'debit'), 0)
             FROM bank_statement_lines
            WHERE tenant_id = OLD.tenant_id AND batch_id = OLD.id) <> OLD.debit_total
       OR (SELECT MIN(transaction_date) FROM bank_statement_lines
            WHERE tenant_id = OLD.tenant_id AND batch_id = OLD.id) <> OLD.period_start
       OR (SELECT MAX(transaction_date) FROM bank_statement_lines
            WHERE tenant_id = OLD.tenant_id AND batch_id = OLD.id) <> OLD.period_end THEN
        RAISE EXCEPTION 'Statement batch totals or period do not match imported lines';
    END IF;
    IF EXISTS (
        SELECT 1
          FROM bank_statement_lines line
          LEFT JOIN bank_statement_line_matches active_match
            ON active_match.tenant_id = line.tenant_id
           AND active_match.statement_line_id = line.id
           AND active_match.status = 'matched'
         WHERE line.tenant_id = OLD.tenant_id
           AND line.batch_id = OLD.id
           AND active_match.id IS NULL
    ) THEN
        RAISE EXCEPTION 'Every statement line must be matched before reconciliation';
    END IF;
    RETURN NEW;
END;
$statement_batch_update_guard$;

CREATE TRIGGER bank_statement_batches_update_guard
BEFORE UPDATE ON bank_statement_batches
FOR EACH ROW EXECUTE FUNCTION guard_bank_statement_batch_update();

CREATE FUNCTION prevent_bank_statement_batch_delete() RETURNS TRIGGER
LANGUAGE plpgsql AS $statement_batch_immutable$
BEGIN
    RAISE EXCEPTION 'Statement batch history is immutable';
END;
$statement_batch_immutable$;

CREATE TRIGGER bank_statement_batches_no_delete
BEFORE DELETE ON bank_statement_batches
FOR EACH ROW EXECUTE FUNCTION prevent_bank_statement_batch_delete();

CREATE FUNCTION guard_bank_statement_line_insert() RETURNS TRIGGER
LANGUAGE plpgsql AS $statement_line_guard$
DECLARE
    batch_status VARCHAR(16);
    batch_currency CHAR(3);
BEGIN
    SELECT status, currency INTO batch_status, batch_currency
      FROM bank_statement_batches
     WHERE tenant_id = NEW.tenant_id AND id = NEW.batch_id
     FOR UPDATE;
    IF batch_status <> 'open' OR NEW.currency <> batch_currency THEN
        RAISE EXCEPTION 'Statement line requires an open batch and matching currency';
    END IF;
    RETURN NEW;
END;
$statement_line_guard$;

CREATE TRIGGER bank_statement_lines_insert_guard
BEFORE INSERT ON bank_statement_lines
FOR EACH ROW EXECUTE FUNCTION guard_bank_statement_line_insert();

CREATE FUNCTION prevent_bank_statement_line_mutation() RETURNS TRIGGER
LANGUAGE plpgsql AS $statement_line_immutable$
BEGIN
    RAISE EXCEPTION 'Imported statement lines are immutable';
END;
$statement_line_immutable$;

CREATE TRIGGER bank_statement_lines_append_only
BEFORE UPDATE OR DELETE ON bank_statement_lines
FOR EACH ROW EXECUTE FUNCTION prevent_bank_statement_line_mutation();

CREATE FUNCTION guard_bank_statement_match_insert() RETURNS TRIGGER
LANGUAGE plpgsql AS $statement_match_guard$
DECLARE
    batch_account_id UUID;
    batch_currency CHAR(3);
    batch_status VARCHAR(16);
    line_direction VARCHAR(8);
    line_amount NUMERIC(19,4);
    line_currency CHAR(3);
    line_reference VARCHAR(160);
    line_external_id VARCHAR(160);
    source_amount NUMERIC(19,4);
    source_currency CHAR(3);
    source_reference VARCHAR(160);
    source_external_id VARCHAR(160);
    source_journal_id UUID;
    source_journal_status VARCHAR(16);
BEGIN
    SELECT status, account_id, currency
      INTO batch_status, batch_account_id, batch_currency
      FROM bank_statement_batches
     WHERE tenant_id = NEW.tenant_id
       AND id = (SELECT batch_id FROM bank_statement_lines
                  WHERE tenant_id = NEW.tenant_id AND id = NEW.statement_line_id)
     FOR UPDATE;
    IF batch_status <> 'open' THEN
        RAISE EXCEPTION 'Only open statement batches can be matched';
    END IF;

    SELECT direction, amount, currency, reference, external_transaction_id
      INTO line_direction, line_amount, line_currency, line_reference, line_external_id
      FROM bank_statement_lines
     WHERE tenant_id = NEW.tenant_id AND id = NEW.statement_line_id
     FOR UPDATE;
    IF line_amount IS NULL OR line_currency <> batch_currency THEN
        RAISE EXCEPTION 'Statement line not found or currency mismatch';
    END IF;

    IF NEW.source_type = 'payment' THEN
        IF NEW.refund_id IS NOT NULL OR line_direction <> 'credit' THEN
            RAISE EXCEPTION 'Incoming statement credits can only match payments';
        END IF;
        SELECT amount, currency, reference, external_transaction_id, journal_entry_id
          INTO source_amount, source_currency, source_reference, source_external_id,
               source_journal_id
          FROM payments
         WHERE tenant_id = NEW.tenant_id AND id = NEW.payment_id;
        IF source_amount IS NULL OR source_amount <> line_amount
           OR source_currency <> line_currency
           OR (NEW.match_method = 'automatic' AND NOT (
               (line_reference IS NOT NULL AND line_reference = source_reference)
               OR (line_external_id IS NOT NULL AND line_external_id = source_external_id)
           )) THEN
            RAISE EXCEPTION 'Statement line does not exactly match the payment reference, amount and currency';
        END IF;
        SELECT status INTO source_journal_status
          FROM journal_entries
         WHERE tenant_id = NEW.tenant_id AND id = source_journal_id;
        IF source_journal_status <> 'posted' OR NOT EXISTS (
            SELECT 1
              FROM journal_lines line
             WHERE line.tenant_id = NEW.tenant_id
               AND line.journal_entry_id = source_journal_id
               AND line.side = 'debit' AND line.amount = source_amount
               AND line.currency = source_currency
               AND line.account_id = batch_account_id
        ) THEN
            RAISE EXCEPTION 'Payment source journal does not debit the statement settlement account';
        END IF;
    ELSE
        IF NEW.payment_id IS NOT NULL OR line_direction <> 'debit' THEN
            RAISE EXCEPTION 'Outgoing statement debits can only match refunds';
        END IF;
        SELECT amount, currency, external_reference, journal_entry_id
          INTO source_amount, source_currency, source_reference, source_journal_id
          FROM payment_refunds
         WHERE tenant_id = NEW.tenant_id AND id = NEW.refund_id;
        IF source_amount IS NULL OR source_amount <> line_amount
           OR source_currency <> line_currency
           OR (NEW.match_method = 'automatic' AND NOT (
               (line_reference IS NOT NULL AND line_reference = source_reference)
               OR (line_external_id IS NOT NULL AND line_external_id = source_reference)
           )) THEN
            RAISE EXCEPTION 'Statement line does not exactly match the refund reference, amount and currency';
        END IF;
        SELECT status INTO source_journal_status
          FROM journal_entries
         WHERE tenant_id = NEW.tenant_id AND id = source_journal_id;
        IF source_journal_status <> 'posted' OR NOT EXISTS (
            SELECT 1
              FROM journal_lines line
             WHERE line.tenant_id = NEW.tenant_id
               AND line.journal_entry_id = source_journal_id
               AND line.side = 'credit' AND line.amount = source_amount
               AND line.currency = source_currency
               AND line.account_id = batch_account_id
        ) THEN
            RAISE EXCEPTION 'Refund source journal does not credit the statement settlement account';
        END IF;
    END IF;
    RETURN NEW;
END;
$statement_match_guard$;

CREATE TRIGGER bank_statement_matches_insert_guard
BEFORE INSERT ON bank_statement_line_matches
FOR EACH ROW EXECUTE FUNCTION guard_bank_statement_match_insert();

CREATE FUNCTION guard_bank_statement_match_update() RETURNS TRIGGER
LANGUAGE plpgsql AS $statement_match_update_guard$
DECLARE
    batch_status VARCHAR(16);
BEGIN
    SELECT batch.status INTO batch_status
      FROM bank_statement_batches batch
      JOIN bank_statement_lines line
        ON line.tenant_id = batch.tenant_id AND line.batch_id = batch.id
     WHERE line.tenant_id = OLD.tenant_id AND line.id = OLD.statement_line_id
     FOR UPDATE OF batch;
    IF batch_status <> 'open'
       OR OLD.status <> 'matched' OR NEW.status <> 'unmatched'
       OR NEW.id <> OLD.id OR NEW.tenant_id <> OLD.tenant_id
       OR NEW.statement_line_id <> OLD.statement_line_id
       OR NEW.source_type <> OLD.source_type
       OR NEW.payment_id IS DISTINCT FROM OLD.payment_id
       OR NEW.refund_id IS DISTINCT FROM OLD.refund_id
       OR NEW.match_method <> OLD.match_method
       OR NEW.match_reason <> OLD.match_reason
       OR NEW.matched_by <> OLD.matched_by OR NEW.matched_at <> OLD.matched_at
       OR NEW.unmatched_by IS NULL OR NEW.unmatched_at IS NULL
       OR NEW.unmatched_at < OLD.matched_at
       OR NEW.unmatch_reason IS NULL
       OR length(btrim(NEW.unmatch_reason)) NOT BETWEEN 3 AND 500 THEN
        RAISE EXCEPTION 'A statement match can only be unmatched once while its batch is open';
    END IF;
    RETURN NEW;
END;
$statement_match_update_guard$;

CREATE TRIGGER bank_statement_matches_update_guard
BEFORE UPDATE ON bank_statement_line_matches
FOR EACH ROW EXECUTE FUNCTION guard_bank_statement_match_update();

CREATE FUNCTION prevent_bank_statement_match_delete() RETURNS TRIGGER
LANGUAGE plpgsql AS $statement_match_immutable$
BEGIN
    RAISE EXCEPTION 'Statement match history cannot be deleted';
END;
$statement_match_immutable$;

CREATE TRIGGER bank_statement_matches_no_delete
BEFORE DELETE ON bank_statement_line_matches
FOR EACH ROW EXECUTE FUNCTION prevent_bank_statement_match_delete();

CREATE FUNCTION record_bank_statement_match_event() RETURNS TRIGGER
LANGUAGE plpgsql AS $statement_match_event$
BEGIN
    INSERT INTO bank_statement_match_events (
        id, tenant_id, statement_line_id, match_id, event_type, source_type,
        payment_id, refund_id, actor_user_id, reason
    ) VALUES (
        gen_random_uuid(), NEW.tenant_id, NEW.statement_line_id, NEW.id, 'matched',
        NEW.source_type, NEW.payment_id, NEW.refund_id, NEW.matched_by, NEW.match_reason
    );
    RETURN NEW;
END;
$statement_match_event$;

CREATE TRIGGER bank_statement_match_event_insert
AFTER INSERT ON bank_statement_line_matches
FOR EACH ROW EXECUTE FUNCTION record_bank_statement_match_event();

CREATE FUNCTION record_bank_statement_unmatch_event() RETURNS TRIGGER
LANGUAGE plpgsql AS $statement_unmatch_event$
BEGIN
    INSERT INTO bank_statement_match_events (
        id, tenant_id, statement_line_id, match_id, event_type, source_type,
        payment_id, refund_id, actor_user_id, reason
    ) VALUES (
        gen_random_uuid(), NEW.tenant_id, NEW.statement_line_id, NEW.id, 'unmatched',
        NEW.source_type, NEW.payment_id, NEW.refund_id, NEW.unmatched_by, NEW.unmatch_reason
    );
    RETURN NEW;
END;
$statement_unmatch_event$;

CREATE TRIGGER bank_statement_match_event_update
AFTER UPDATE OF status ON bank_statement_line_matches
FOR EACH ROW WHEN (OLD.status = 'matched' AND NEW.status = 'unmatched')
EXECUTE FUNCTION record_bank_statement_unmatch_event();

CREATE FUNCTION prevent_bank_statement_match_event_mutation() RETURNS TRIGGER
LANGUAGE plpgsql AS $statement_match_event_immutable$
BEGIN
    RAISE EXCEPTION 'Statement match events are append-only';
END;
$statement_match_event_immutable$;

CREATE TRIGGER bank_statement_match_events_append_only
BEFORE UPDATE OR DELETE ON bank_statement_match_events
FOR EACH ROW EXECUTE FUNCTION prevent_bank_statement_match_event_mutation();

COMMIT;
