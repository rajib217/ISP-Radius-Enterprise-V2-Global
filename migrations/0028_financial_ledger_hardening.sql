-- Harden the existing double-entry journal foundation before financial posting.
-- Posted entries are immutable; corrections use an exact linked reversal.
BEGIN;

-- An account's configured currency must match every line posted to it.
ALTER TABLE chart_of_accounts
    ADD CONSTRAINT chart_of_accounts_tenant_id_id_currency_key
    UNIQUE (tenant_id, id, currency);

ALTER TABLE journal_lines
    ADD CONSTRAINT journal_lines_account_currency_fk
    FOREIGN KEY (tenant_id, account_id, currency)
    REFERENCES chart_of_accounts (tenant_id, id, currency)
    ON DELETE RESTRICT;

-- Serialize line changes against posting and reject every mutation after posting.
CREATE OR REPLACE FUNCTION prevent_posted_journal_line_mutation() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    target_tenant UUID;
    target_entry UUID;
    current_status VARCHAR(16);
BEGIN
    IF TG_OP = 'UPDATE'
       AND (NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
            OR NEW.journal_entry_id IS DISTINCT FROM OLD.journal_entry_id) THEN
        RAISE EXCEPTION 'Journal lines cannot be moved between journal entries';
    END IF;

    target_tenant := COALESCE(NEW.tenant_id, OLD.tenant_id);
    target_entry := COALESCE(NEW.journal_entry_id, OLD.journal_entry_id);

    SELECT status
      INTO current_status
      FROM journal_entries
     WHERE tenant_id = target_tenant AND id = target_entry
     FOR UPDATE;

    IF current_status IS NULL THEN
        RAISE EXCEPTION 'Journal entry does not exist';
    END IF;
    IF current_status <> 'draft' THEN
        RAISE EXCEPTION 'Journal lines may only be changed while the journal is draft';
    END IF;

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

-- Header fields become immutable when posted. The only allowed transition
-- from posted is posted -> reversed, with every other field unchanged.
CREATE OR REPLACE FUNCTION guard_journal_entry_header() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Journal entries cannot be deleted; use a linked reversal';
    END IF;

    IF OLD.status IN ('posted', 'reversed') THEN
        IF OLD.status = 'posted'
           AND NEW.status = 'reversed'
           AND NEW.id IS NOT DISTINCT FROM OLD.id
           AND NEW.tenant_id IS NOT DISTINCT FROM OLD.tenant_id
           AND NEW.reference IS NOT DISTINCT FROM OLD.reference
           AND NEW.description IS NOT DISTINCT FROM OLD.description
           AND NEW.effective_at IS NOT DISTINCT FROM OLD.effective_at
           AND NEW.created_at IS NOT DISTINCT FROM OLD.created_at
           AND NEW.reversal_of IS NOT DISTINCT FROM OLD.reversal_of THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'Posted or reversed journal headers are immutable';
    END IF;

    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'Journal identity fields are immutable';
    END IF;
    IF NEW.status NOT IN ('draft', 'posted') THEN
        RAISE EXCEPTION 'A draft journal may only remain draft or become posted';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER journal_entries_header_guard
BEFORE UPDATE OR DELETE ON journal_entries
FOR EACH ROW EXECUTE FUNCTION guard_journal_entry_header();

-- Deferred validation makes reversal and original-state transition atomic.
-- The reversal must exactly invert the original account/currency totals.
CREATE OR REPLACE FUNCTION assert_journal_reversal_integrity() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    original_status VARCHAR(16);
    has_mismatch BOOLEAN;
    has_posted_reversal BOOLEAN;
BEGIN
    IF NEW.status = 'reversed' THEN
        SELECT EXISTS (
            SELECT 1
              FROM journal_entries reversal
             WHERE reversal.tenant_id = NEW.tenant_id
               AND reversal.reversal_of = NEW.id
               AND reversal.status = 'posted'
        ) INTO has_posted_reversal;

        IF NOT has_posted_reversal THEN
            RAISE EXCEPTION 'A reversed journal requires one posted linked reversal';
        END IF;
    END IF;

    IF NEW.reversal_of IS NOT NULL AND NEW.status = 'posted' THEN
        SELECT status
          INTO original_status
          FROM journal_entries
         WHERE tenant_id = NEW.tenant_id AND id = NEW.reversal_of;

        IF original_status IS DISTINCT FROM 'reversed' THEN
            RAISE EXCEPTION 'A posted reversal requires its original journal to be reversed';
        END IF;

        SELECT EXISTS (
            WITH original_totals AS (
                SELECT account_id, currency,
                       COALESCE(SUM(amount) FILTER (WHERE side = 'debit'), 0) AS debits,
                       COALESCE(SUM(amount) FILTER (WHERE side = 'credit'), 0) AS credits
                  FROM journal_lines
                 WHERE tenant_id = NEW.tenant_id
                   AND journal_entry_id = NEW.reversal_of
                 GROUP BY account_id, currency
            ),
            reversal_totals AS (
                SELECT account_id, currency,
                       COALESCE(SUM(amount) FILTER (WHERE side = 'debit'), 0) AS debits,
                       COALESCE(SUM(amount) FILTER (WHERE side = 'credit'), 0) AS credits
                  FROM journal_lines
                 WHERE tenant_id = NEW.tenant_id
                   AND journal_entry_id = NEW.id
                 GROUP BY account_id, currency
            )
            SELECT 1
              FROM original_totals original
              FULL OUTER JOIN reversal_totals reversal
                USING (account_id, currency)
             WHERE COALESCE(original.debits, 0) <> COALESCE(reversal.credits, 0)
                OR COALESCE(original.credits, 0) <> COALESCE(reversal.debits, 0)
        ) INTO has_mismatch;

        IF has_mismatch THEN
            RAISE EXCEPTION 'Reversal lines must exactly invert original account totals';
        END IF;
    END IF;

    RETURN NEW;
END;
$$;

CREATE CONSTRAINT TRIGGER journal_reversal_integrity_check
AFTER INSERT OR UPDATE ON journal_entries
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION assert_journal_reversal_integrity();

COMMIT;
