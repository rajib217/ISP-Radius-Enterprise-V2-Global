-- Tenant-configured retained-earnings profiles and immutable fiscal closing journals.
BEGIN;

ALTER TABLE fiscal_period_closures
    ADD COLUMN income_statement_closed BOOLEAN NOT NULL DEFAULT FALSE;

CREATE TABLE fiscal_period_closing_profiles (
    tenant_id UUID NOT NULL,
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    retained_earnings_account_id UUID NOT NULL,
    updated_by UUID NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, currency),
    FOREIGN KEY (tenant_id, retained_earnings_account_id)
        REFERENCES chart_of_accounts (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, updated_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT
);

CREATE FUNCTION guard_fiscal_period_closing_profile() RETURNS TRIGGER
LANGUAGE plpgsql AS $closing_profile_guard$
DECLARE
    account_type VARCHAR(16);
    account_currency CHAR(3);
    account_active BOOLEAN;
BEGIN
    SELECT account.account_type, account.currency, account.is_active
      INTO account_type, account_currency, account_active
      FROM chart_of_accounts account
     WHERE account.tenant_id = NEW.tenant_id
       AND account.id = NEW.retained_earnings_account_id
     FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Retained-earnings account must belong to the active tenant';
    END IF;
    IF account_type <> 'equity' THEN
        RAISE EXCEPTION 'Retained-earnings account must be an equity account';
    END IF;
    IF account_currency <> NEW.currency THEN
        RAISE EXCEPTION 'Retained-earnings account currency must match the profile currency';
    END IF;
    IF NOT account_active THEN
        RAISE EXCEPTION 'Retained-earnings account must be active';
    END IF;
    RETURN NEW;
END;
$closing_profile_guard$;

CREATE TRIGGER fiscal_period_closing_profiles_guard
BEFORE INSERT OR UPDATE ON fiscal_period_closing_profiles
FOR EACH ROW EXECUTE FUNCTION guard_fiscal_period_closing_profile();

CREATE TABLE fiscal_period_closing_entries (
    tenant_id UUID NOT NULL,
    closure_id UUID NOT NULL,
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    journal_entry_id UUID NOT NULL,
    retained_earnings_account_id UUID NOT NULL,
    net_income NUMERIC(19,4) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, closure_id, currency),
    UNIQUE (tenant_id, journal_entry_id),
    FOREIGN KEY (tenant_id, closure_id)
        REFERENCES fiscal_period_closures (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, journal_entry_id)
        REFERENCES journal_entries (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, retained_earnings_account_id)
        REFERENCES chart_of_accounts (tenant_id, id) ON DELETE RESTRICT
);

CREATE INDEX fiscal_period_closing_entries_journal_idx
    ON fiscal_period_closing_entries (tenant_id, journal_entry_id);

CREATE FUNCTION guard_fiscal_period_closing_entry_insert() RETURNS TRIGGER
LANGUAGE plpgsql AS $closing_entry_guard$
DECLARE
    closure_start DATE;
    closure_end DATE;
    closure_timezone VARCHAR(64);
    closure_enabled BOOLEAN;
    account_type VARCHAR(16);
    account_currency CHAR(3);
    journal_status VARCHAR(16);
    journal_effective_at TIMESTAMPTZ;
BEGIN
    SELECT period_start, period_end, timezone_snapshot, income_statement_closed
      INTO closure_start, closure_end, closure_timezone, closure_enabled
      FROM fiscal_period_closures
     WHERE tenant_id = NEW.tenant_id AND id = NEW.closure_id;
    IF NOT FOUND OR NOT closure_enabled THEN
        RAISE EXCEPTION 'Closing-entry records require an income-statement-closed fiscal period';
    END IF;

    SELECT account.account_type, account.currency
      INTO account_type, account_currency
      FROM chart_of_accounts account
     WHERE account.tenant_id = NEW.tenant_id
       AND account.id = NEW.retained_earnings_account_id;
    IF NOT FOUND OR account_type <> 'equity' OR account_currency <> NEW.currency THEN
        RAISE EXCEPTION 'Closing-entry retained-earnings account must be matching tenant equity';
    END IF;

    SELECT status, effective_at
      INTO journal_status, journal_effective_at
      FROM journal_entries
     WHERE tenant_id = NEW.tenant_id AND id = NEW.journal_entry_id;
    IF NOT FOUND OR journal_status <> 'posted' THEN
        RAISE EXCEPTION 'Fiscal-period closing journal must already be posted';
    END IF;
    IF journal_effective_at < (
           closure_start::timestamp AT TIME ZONE closure_timezone
       )
       OR journal_effective_at >= (
           (closure_end + 1)::timestamp AT TIME ZONE closure_timezone
       ) THEN
        RAISE EXCEPTION 'Fiscal-period closing journal must be effective inside its closed period';
    END IF;
    RETURN NEW;
END;
$closing_entry_guard$;

CREATE TRIGGER fiscal_period_closing_entries_insert_guard
BEFORE INSERT ON fiscal_period_closing_entries
FOR EACH ROW EXECUTE FUNCTION guard_fiscal_period_closing_entry_insert();

CREATE FUNCTION prevent_fiscal_period_closing_entry_mutation() RETURNS TRIGGER
LANGUAGE plpgsql AS $closing_entry_immutable$
BEGIN
    RAISE EXCEPTION 'Fiscal-period closing-entry history is immutable';
END;
$closing_entry_immutable$;

CREATE TRIGGER fiscal_period_closing_entries_append_only
BEFORE UPDATE OR DELETE ON fiscal_period_closing_entries
FOR EACH ROW EXECUTE FUNCTION prevent_fiscal_period_closing_entry_mutation();

CREATE FUNCTION guard_closing_profile_account_deactivation() RETURNS TRIGGER
LANGUAGE plpgsql AS $closing_account_guard$
BEGIN
    IF OLD.is_active AND NOT NEW.is_active AND (
        EXISTS (
            SELECT 1 FROM fiscal_period_closing_profiles profile
             WHERE profile.tenant_id = OLD.tenant_id
               AND profile.retained_earnings_account_id = OLD.id
        )
        OR EXISTS (
            SELECT 1 FROM fiscal_period_closing_entries closing
             WHERE closing.tenant_id = OLD.tenant_id
               AND closing.retained_earnings_account_id = OLD.id
        )
    ) THEN
        RAISE EXCEPTION 'Retained-earnings account is referenced by fiscal-period closing history';
    END IF;
    RETURN NEW;
END;
$closing_account_guard$;

CREATE TRIGGER chart_accounts_closing_profile_deactivation_guard
BEFORE UPDATE OF is_active ON chart_of_accounts
FOR EACH ROW EXECUTE FUNCTION guard_closing_profile_account_deactivation();

COMMIT;
