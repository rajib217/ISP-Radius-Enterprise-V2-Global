-- Effective-dated cash-flow account classification for direct-method reporting.
BEGIN;

CREATE TABLE cash_flow_account_profiles (
    tenant_id UUID NOT NULL,
    account_id UUID NOT NULL,
    classification VARCHAR(20) NOT NULL CHECK (
        classification IN ('cash_equivalent', 'operating', 'investing', 'financing')
    ),
    effective_from DATE NOT NULL,
    effective_to DATE,
    configured_by UUID NOT NULL,
    reason VARCHAR(500) NOT NULL CHECK (length(btrim(reason)) BETWEEN 3 AND 500),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, account_id, effective_from),
    FOREIGN KEY (tenant_id, account_id)
        REFERENCES chart_of_accounts (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, configured_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    CHECK (effective_to IS NULL OR effective_to > effective_from)
);

CREATE UNIQUE INDEX cash_flow_account_profiles_current_idx
    ON cash_flow_account_profiles (tenant_id, account_id)
    WHERE effective_to IS NULL;

CREATE INDEX cash_flow_account_profiles_classification_idx
    ON cash_flow_account_profiles (tenant_id, classification, effective_from);

CREATE INDEX IF NOT EXISTS journal_entries_tenant_effective_at_idx
    ON journal_entries (tenant_id, effective_at)
    WHERE status IN ('posted', 'reversed');

CREATE FUNCTION guard_cash_flow_account_profile_insert() RETURNS TRIGGER
LANGUAGE plpgsql AS $cash_flow_profile_insert$
DECLARE
    account_type VARCHAR(16);
    account_active BOOLEAN;
BEGIN
    SELECT account.account_type, account.is_active
      INTO account_type, account_active
      FROM chart_of_accounts account
     WHERE account.tenant_id = NEW.tenant_id
       AND account.id = NEW.account_id
     FOR UPDATE;
    IF NOT FOUND OR NOT account_active THEN
        RAISE EXCEPTION 'Cash-flow profile account must exist and be active in the tenant';
    END IF;
    IF NEW.classification = 'cash_equivalent' AND account_type <> 'asset' THEN
        RAISE EXCEPTION 'Cash-equivalent accounts must have account_type asset';
    END IF;
    IF NEW.classification = 'cash_equivalent' AND NEW.effective_to IS NOT NULL THEN
        RAISE EXCEPTION 'Cash-equivalent classification must remain active for account history';
    END IF;
    IF EXISTS (
        SELECT 1
          FROM cash_flow_account_profiles existing
         WHERE existing.tenant_id = NEW.tenant_id
           AND existing.account_id = NEW.account_id
           AND daterange(existing.effective_from, existing.effective_to, '[)')
               && daterange(NEW.effective_from, NEW.effective_to, '[)')
    ) THEN
        RAISE EXCEPTION 'Cash-flow account profile effective dates cannot overlap';
    END IF;
    IF (
        NEW.classification = 'cash_equivalent'
        AND EXISTS (
            SELECT 1 FROM cash_flow_account_profiles existing
             WHERE existing.tenant_id = NEW.tenant_id
               AND existing.account_id = NEW.account_id
               AND existing.classification <> 'cash_equivalent'
        )
    ) OR (
        NEW.classification <> 'cash_equivalent'
        AND EXISTS (
            SELECT 1 FROM cash_flow_account_profiles existing
             WHERE existing.tenant_id = NEW.tenant_id
               AND existing.account_id = NEW.account_id
               AND existing.classification = 'cash_equivalent'
        )
    ) THEN
        RAISE EXCEPTION 'Cash-equivalent designation is permanent for an account';
    END IF;
    RETURN NEW;
END;
$cash_flow_profile_insert$;

CREATE TRIGGER cash_flow_account_profiles_insert_guard
BEFORE INSERT ON cash_flow_account_profiles
FOR EACH ROW EXECUTE FUNCTION guard_cash_flow_account_profile_insert();

CREATE FUNCTION guard_cash_flow_account_profile_update() RETURNS TRIGGER
LANGUAGE plpgsql AS $cash_flow_profile_update$
BEGIN
    IF OLD.classification = 'cash_equivalent'
       OR OLD.effective_to IS NOT NULL
       OR NEW.effective_to IS NULL
       OR NEW.effective_to <= OLD.effective_from
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.account_id IS DISTINCT FROM OLD.account_id
       OR NEW.classification IS DISTINCT FROM OLD.classification
       OR NEW.effective_from IS DISTINCT FROM OLD.effective_from
       OR NEW.configured_by IS DISTINCT FROM OLD.configured_by
       OR NEW.reason IS DISTINCT FROM OLD.reason
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'Cash-flow profile history is immutable except closing an active interval';
    END IF;
    RETURN NEW;
END;
$cash_flow_profile_update$;

CREATE TRIGGER cash_flow_account_profiles_update_guard
BEFORE UPDATE ON cash_flow_account_profiles
FOR EACH ROW EXECUTE FUNCTION guard_cash_flow_account_profile_update();

CREATE FUNCTION prevent_cash_flow_account_profile_delete() RETURNS TRIGGER
LANGUAGE plpgsql AS $cash_flow_profile_delete$
BEGIN
    RAISE EXCEPTION 'Cash-flow profile history cannot be deleted';
END;
$cash_flow_profile_delete$;

CREATE TRIGGER cash_flow_account_profiles_no_delete
BEFORE DELETE ON cash_flow_account_profiles
FOR EACH ROW EXECUTE FUNCTION prevent_cash_flow_account_profile_delete();

CREATE FUNCTION guard_cash_flow_profile_account_deactivation() RETURNS TRIGGER
LANGUAGE plpgsql AS $cash_flow_account_deactivation$
BEGIN
    IF OLD.is_active AND NOT NEW.is_active AND EXISTS (
        SELECT 1 FROM cash_flow_account_profiles profile
         WHERE profile.tenant_id = OLD.tenant_id
           AND profile.account_id = OLD.id
    ) THEN
        RAISE EXCEPTION 'Account is referenced by cash-flow profile history '
            'and cannot be deactivated';
    END IF;
    RETURN NEW;
END;
$cash_flow_account_deactivation$;

CREATE TRIGGER chart_accounts_cash_flow_profile_deactivation_guard
BEFORE UPDATE OF is_active ON chart_of_accounts
FOR EACH ROW EXECUTE FUNCTION guard_cash_flow_profile_account_deactivation();

COMMIT;
