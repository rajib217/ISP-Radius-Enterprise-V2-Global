-- Immutable fiscal-period closure and period-end trial-balance snapshots.
BEGIN;

CREATE TABLE fiscal_period_closures (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    timezone_snapshot VARCHAR(64) NOT NULL,
    close_reason VARCHAR(500) NOT NULL
        CHECK (length(btrim(close_reason)) BETWEEN 3 AND 500),
    closed_by UUID NOT NULL,
    closed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, period_start, period_end),
    FOREIGN KEY (closed_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, closed_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    CHECK (period_start <= period_end)
);

CREATE INDEX fiscal_period_closures_range_idx
    ON fiscal_period_closures (tenant_id, period_start, period_end);

CREATE INDEX journal_entries_draft_effective_idx
    ON journal_entries (tenant_id, effective_at)
    WHERE status = 'draft';

CREATE INDEX journal_entries_posted_effective_idx
    ON journal_entries (tenant_id, effective_at)
    WHERE status IN ('posted', 'reversed');

CREATE INDEX journal_lines_journal_account_idx
    ON journal_lines (tenant_id, journal_entry_id, account_id, currency, side);

CREATE INDEX bank_statement_batches_open_period_idx
    ON bank_statement_batches (tenant_id, period_start, period_end)
    WHERE status = 'open';

CREATE TABLE fiscal_period_close_balances (
    tenant_id UUID NOT NULL,
    closure_id UUID NOT NULL,
    account_id UUID NOT NULL,
    account_code_snapshot VARCHAR(32) NOT NULL,
    account_name_snapshot VARCHAR(160) NOT NULL,
    account_type_snapshot VARCHAR(16) NOT NULL
        CHECK (account_type_snapshot IN ('asset', 'liability', 'equity', 'revenue', 'expense')),
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    debit_total NUMERIC(19,4) NOT NULL CHECK (debit_total >= 0),
    credit_total NUMERIC(19,4) NOT NULL CHECK (credit_total >= 0),
    debit_balance NUMERIC(19,4) NOT NULL CHECK (debit_balance >= 0),
    credit_balance NUMERIC(19,4) NOT NULL CHECK (credit_balance >= 0),
    PRIMARY KEY (tenant_id, closure_id, account_id, currency),
    FOREIGN KEY (tenant_id, closure_id)
        REFERENCES fiscal_period_closures (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, account_id)
        REFERENCES chart_of_accounts (tenant_id, id) ON DELETE RESTRICT,
    CHECK (debit_balance = GREATEST(debit_total - credit_total, 0)),
    CHECK (credit_balance = GREATEST(credit_total - debit_total, 0)),
    CHECK (debit_balance = 0 OR credit_balance = 0)
);

CREATE INDEX fiscal_period_close_balances_trial_idx
    ON fiscal_period_close_balances (tenant_id, closure_id, currency, account_code_snapshot);

CREATE FUNCTION guard_fiscal_period_closure_insert() RETURNS TRIGGER
LANGUAGE plpgsql AS $fiscal_period_close_guard$
DECLARE
    tenant_timezone VARCHAR(64);
    period_start_at TIMESTAMPTZ;
    period_end_exclusive TIMESTAMPTZ;
BEGIN
    -- Exclusive tenant lock serializes period close with journal and statement writes.
    SELECT timezone INTO tenant_timezone
      FROM tenants
     WHERE id = NEW.tenant_id
     FOR UPDATE;
    IF tenant_timezone IS NULL OR NEW.timezone_snapshot <> tenant_timezone
       OR NOT EXISTS (
           SELECT 1 FROM pg_timezone_names WHERE name = tenant_timezone
       ) THEN
        RAISE EXCEPTION 'Fiscal-period timezone must match a valid tenant timezone';
    END IF;
    IF NEW.period_end >= (clock_timestamp() AT TIME ZONE tenant_timezone)::date THEN
        RAISE EXCEPTION 'Only completed fiscal periods can be closed';
    END IF;
    period_start_at := NEW.period_start::timestamp AT TIME ZONE tenant_timezone;
    period_end_exclusive := (NEW.period_end + 1)::timestamp AT TIME ZONE tenant_timezone;

    IF EXISTS (
        SELECT 1
          FROM fiscal_period_closures existing
         WHERE existing.tenant_id = NEW.tenant_id
           AND existing.period_start <= NEW.period_end
           AND existing.period_end >= NEW.period_start
    ) THEN
        RAISE EXCEPTION 'Fiscal-period closures cannot overlap';
    END IF;

    IF EXISTS (
        SELECT 1
          FROM journal_entries entry
         WHERE entry.tenant_id = NEW.tenant_id
           AND entry.status = 'draft'
           AND entry.effective_at >= period_start_at
           AND entry.effective_at < period_end_exclusive
    ) THEN
        RAISE EXCEPTION 'Draft journal entries must be resolved before closing the fiscal period';
    END IF;

    IF EXISTS (
        SELECT 1
          FROM bank_statement_batches batch
         WHERE batch.tenant_id = NEW.tenant_id
           AND batch.status = 'open'
           AND batch.period_start <= NEW.period_end
           AND batch.period_end >= NEW.period_start
    ) THEN
        RAISE EXCEPTION 'All overlapping bank statement batches must be reconciled before fiscal-period close';
    END IF;
    RETURN NEW;
END;
$fiscal_period_close_guard$;

CREATE TRIGGER fiscal_period_closures_insert_guard
BEFORE INSERT ON fiscal_period_closures
FOR EACH ROW EXECUTE FUNCTION guard_fiscal_period_closure_insert();

CREATE FUNCTION capture_fiscal_period_close_balances() RETURNS TRIGGER
LANGUAGE plpgsql AS $fiscal_period_snapshot$
BEGIN
    INSERT INTO fiscal_period_close_balances (
        tenant_id, closure_id, account_id, account_code_snapshot,
        account_name_snapshot, account_type_snapshot, currency,
        debit_total, credit_total, debit_balance, credit_balance
    )
    SELECT
        NEW.tenant_id,
        NEW.id,
        account.id,
        account.code,
        account.name,
        account.account_type,
        account.currency,
        COALESCE(SUM(line.amount) FILTER (
            WHERE entry.id IS NOT NULL AND line.side = 'debit'
        ), 0),
        COALESCE(SUM(line.amount) FILTER (
            WHERE entry.id IS NOT NULL AND line.side = 'credit'
        ), 0),
        GREATEST(
            COALESCE(SUM(line.amount) FILTER (
                WHERE entry.id IS NOT NULL AND line.side = 'debit'
            ), 0)
            -
            COALESCE(SUM(line.amount) FILTER (
                WHERE entry.id IS NOT NULL AND line.side = 'credit'
            ), 0),
            0
        ),
        GREATEST(
            COALESCE(SUM(line.amount) FILTER (
                WHERE entry.id IS NOT NULL AND line.side = 'credit'
            ), 0)
            -
            COALESCE(SUM(line.amount) FILTER (
                WHERE entry.id IS NOT NULL AND line.side = 'debit'
            ), 0),
            0
        )
      FROM chart_of_accounts account
      LEFT JOIN journal_lines line
        ON line.tenant_id = account.tenant_id
       AND line.account_id = account.id
       AND line.currency = account.currency
      LEFT JOIN journal_entries entry
        ON entry.tenant_id = line.tenant_id
       AND entry.id = line.journal_entry_id
       AND entry.status IN ('posted', 'reversed')
       AND entry.effective_at < (
           (NEW.period_end + 1)::timestamp AT TIME ZONE NEW.timezone_snapshot
       )
     WHERE account.tenant_id = NEW.tenant_id
     GROUP BY account.id, account.code, account.name,
              account.account_type, account.currency;

    IF EXISTS (
        SELECT 1
          FROM fiscal_period_close_balances balance
         WHERE balance.tenant_id = NEW.tenant_id
           AND balance.closure_id = NEW.id
         GROUP BY balance.currency
        HAVING SUM(balance.debit_balance) <> SUM(balance.credit_balance)
    ) THEN
        RAISE EXCEPTION 'Fiscal-period trial balance is not balanced by currency';
    END IF;
    RETURN NEW;
END;
$fiscal_period_snapshot$;

CREATE TRIGGER fiscal_period_closures_capture_balances
AFTER INSERT ON fiscal_period_closures
FOR EACH ROW EXECUTE FUNCTION capture_fiscal_period_close_balances();

CREATE FUNCTION prevent_fiscal_period_closure_mutation() RETURNS TRIGGER
LANGUAGE plpgsql AS $fiscal_period_closure_immutable$
BEGIN
    RAISE EXCEPTION 'Fiscal-period closure history is immutable and cannot be reopened';
END;
$fiscal_period_closure_immutable$;

CREATE TRIGGER fiscal_period_closures_append_only
BEFORE UPDATE OR DELETE ON fiscal_period_closures
FOR EACH ROW EXECUTE FUNCTION prevent_fiscal_period_closure_mutation();

CREATE FUNCTION prevent_fiscal_period_balance_mutation() RETURNS TRIGGER
LANGUAGE plpgsql AS $fiscal_period_balance_immutable$
BEGIN
    RAISE EXCEPTION 'Fiscal-period trial-balance snapshots are immutable';
END;
$fiscal_period_balance_immutable$;

CREATE TRIGGER fiscal_period_close_balances_append_only
BEFORE UPDATE OR DELETE ON fiscal_period_close_balances
FOR EACH ROW EXECUTE FUNCTION prevent_fiscal_period_balance_mutation();

CREATE FUNCTION guard_journal_entry_fiscal_period() RETURNS TRIGGER
LANGUAGE plpgsql AS $journal_fiscal_period_guard$
BEGIN
    -- A posted journal may be marked reversed after its original period closes.
    -- The new reversal journal is independently checked when it is inserted/posted.
    IF TG_OP = 'UPDATE' THEN
        IF OLD.status = 'posted' AND NEW.status = 'reversed' THEN
            RETURN NEW;
        END IF;
    END IF;

    -- KEY SHARE permits concurrent journal writes but waits behind period close.
    PERFORM id
      FROM tenants
     WHERE id = NEW.tenant_id
     FOR KEY SHARE;
    IF EXISTS (
        SELECT 1
          FROM fiscal_period_closures closure
         WHERE closure.tenant_id = NEW.tenant_id
           AND NEW.effective_at >= (
               closure.period_start::timestamp AT TIME ZONE closure.timezone_snapshot
           )
           AND NEW.effective_at < (
               (closure.period_end + 1)::timestamp AT TIME ZONE closure.timezone_snapshot
           )
    ) THEN
        RAISE EXCEPTION 'Journal entries cannot be created or posted in a closed fiscal period';
    END IF;
    RETURN NEW;
END;
$journal_fiscal_period_guard$;

CREATE TRIGGER journal_entries_fiscal_period_insert_guard
BEFORE INSERT ON journal_entries
FOR EACH ROW EXECUTE FUNCTION guard_journal_entry_fiscal_period();

CREATE TRIGGER journal_entries_fiscal_period_update_guard
BEFORE UPDATE OF effective_at, status ON journal_entries
FOR EACH ROW EXECUTE FUNCTION guard_journal_entry_fiscal_period();

CREATE FUNCTION guard_statement_batch_fiscal_period() RETURNS TRIGGER
LANGUAGE plpgsql AS $statement_fiscal_period_guard$
BEGIN
    PERFORM id
      FROM tenants
     WHERE id = NEW.tenant_id
     FOR KEY SHARE;

    IF EXISTS (
        SELECT 1
          FROM fiscal_period_closures closure
         WHERE closure.tenant_id = NEW.tenant_id
           AND closure.period_start <= NEW.period_end
           AND closure.period_end >= NEW.period_start
    ) THEN
        RAISE EXCEPTION 'Bank statement batches cannot be imported or changed in a closed fiscal period';
    END IF;
    RETURN NEW;
END;
$statement_fiscal_period_guard$;

CREATE TRIGGER bank_statement_batches_fiscal_period_guard
BEFORE INSERT OR UPDATE OF period_start, period_end, status
ON bank_statement_batches
FOR EACH ROW EXECUTE FUNCTION guard_statement_batch_fiscal_period();

COMMIT;
