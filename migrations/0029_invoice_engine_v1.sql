-- Tenant-scoped invoice drafts and immutable issued invoice snapshots.
BEGIN;

CREATE TABLE invoice_number_counters (
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    numbering_year SMALLINT NOT NULL CHECK (numbering_year BETWEEN 2000 AND 9999),
    next_value BIGINT NOT NULL DEFAULT 1 CHECK (next_value > 0),
    PRIMARY KEY (tenant_id, numbering_year)
);

CREATE TABLE invoices (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    subscriber_id UUID NOT NULL,
    invoice_number VARCHAR(40),
    status VARCHAR(16) NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'issued')),
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    customer_name_snapshot VARCHAR(160) NOT NULL,
    customer_username_snapshot VARCHAR(128) NOT NULL,
    issue_date DATE,
    due_date DATE NOT NULL,
    service_period_start DATE,
    service_period_end DATE,
    subtotal NUMERIC(19,4) NOT NULL DEFAULT 0 CHECK (subtotal >= 0),
    discount_total NUMERIC(19,4) NOT NULL DEFAULT 0 CHECK (discount_total >= 0),
    tax_total NUMERIC(19,4) NOT NULL DEFAULT 0 CHECK (tax_total >= 0),
    total NUMERIC(19,4) NOT NULL DEFAULT 0 CHECK (total >= 0),
    idempotency_key VARCHAR(128) NOT NULL,
    request_digest CHAR(64) NOT NULL CHECK (request_digest ~ '^[0-9a-f]{64}
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    issued_at TIMESTAMPTZ,
    journal_entry_id UUID,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, invoice_number),
    UNIQUE (tenant_id, idempotency_key),
    FOREIGN KEY (tenant_id, subscriber_id)
        REFERENCES subscribers (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (created_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, created_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, journal_entry_id)
        REFERENCES journal_entries (tenant_id, id) ON DELETE RESTRICT,
    CHECK (due_date >= COALESCE(issue_date, due_date)),
    CHECK (
        (status = 'draft' AND invoice_number IS NULL AND issue_date IS NULL
         AND issued_at IS NULL AND journal_entry_id IS NULL)
        OR
        (status = 'issued' AND invoice_number IS NOT NULL AND issue_date IS NOT NULL
         AND issued_at IS NOT NULL AND journal_entry_id IS NOT NULL)
    ),
    CHECK (service_period_end IS NULL OR service_period_start IS NOT NULL),
    CHECK (service_period_start IS NULL OR service_period_end >= service_period_start)
);

CREATE INDEX invoices_subscriber_created_idx
    ON invoices (tenant_id, subscriber_id, created_at DESC);
CREATE INDEX invoices_status_due_idx
    ON invoices (tenant_id, status, due_date);

CREATE TABLE invoice_lines (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    invoice_id UUID NOT NULL,
    line_number SMALLINT NOT NULL CHECK (line_number > 0),
    service_plan_id UUID,
    description_snapshot VARCHAR(500) NOT NULL,
    plan_code_snapshot VARCHAR(64),
    plan_name_snapshot VARCHAR(160),
    quantity NUMERIC(19,4) NOT NULL CHECK (quantity > 0),
    unit_price NUMERIC(19,4) NOT NULL CHECK (unit_price >= 0),
    discount_amount NUMERIC(19,4) NOT NULL DEFAULT 0 CHECK (discount_amount >= 0),
    tax_rate NUMERIC(9,6) NOT NULL DEFAULT 0 CHECK (tax_rate >= 0 AND tax_rate <= 1),
    tax_amount NUMERIC(19,4) NOT NULL DEFAULT 0 CHECK (tax_amount >= 0),
    line_total NUMERIC(19,4) NOT NULL CHECK (line_total >= 0),
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, invoice_id, line_number),
    FOREIGN KEY (tenant_id, invoice_id)
        REFERENCES invoices (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, service_plan_id)
        REFERENCES service_plans (tenant_id, id) ON DELETE RESTRICT,
    CHECK (discount_amount <= quantity * unit_price),
    CHECK (line_total = round(quantity * unit_price, 4) - discount_amount + tax_amount)
);

CREATE TABLE invoice_posting_profiles (
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}

CREATE FUNCTION guard_invoice_header() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'draft' OR NEW.invoice_number IS NOT NULL
           OR NEW.issue_date IS NOT NULL OR NEW.issued_at IS NOT NULL THEN
            RAISE EXCEPTION 'Invoices must be created as drafts';
        END IF;
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF OLD.status = 'issued' THEN
            RAISE EXCEPTION 'Issued invoices cannot be deleted';
        END IF;
        RETURN OLD;
    END IF;

    IF OLD.status = 'issued' THEN
        RAISE EXCEPTION 'Issued invoices are immutable';
    END IF;

    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.subscriber_id IS DISTINCT FROM OLD.subscriber_id
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.created_at IS DISTINCT FROM OLD.created_at
       OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key THEN
        RAISE EXCEPTION 'Invoice identity fields are immutable';
    END IF;
    IF NEW.status NOT IN ('draft', 'issued') THEN
        RAISE EXCEPTION 'Invalid invoice state transition';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER invoices_header_guard
BEFORE INSERT OR UPDATE OR DELETE ON invoices
FOR EACH ROW EXECUTE FUNCTION guard_invoice_header();

CREATE FUNCTION guard_invoice_line_mutation() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    target_tenant UUID;
    target_invoice UUID;
    current_status VARCHAR(16);
BEGIN
    IF TG_OP = 'UPDATE'
       AND (NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
            OR NEW.invoice_id IS DISTINCT FROM OLD.invoice_id) THEN
        RAISE EXCEPTION 'Invoice lines cannot be moved between invoices';
    END IF;
    target_tenant := COALESCE(NEW.tenant_id, OLD.tenant_id);
    target_invoice := COALESCE(NEW.invoice_id, OLD.invoice_id);
    SELECT status INTO current_status
      FROM invoices
     WHERE tenant_id = target_tenant AND id = target_invoice
     FOR UPDATE;
    IF current_status IS DISTINCT FROM 'draft' THEN
        RAISE EXCEPTION 'Invoice lines may only be changed while invoice is draft';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER invoice_lines_draft_only
BEFORE INSERT OR UPDATE OR DELETE ON invoice_lines
FOR EACH ROW EXECUTE FUNCTION guard_invoice_line_mutation();

CREATE FUNCTION assert_invoice_issue_totals() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    line_count BIGINT;
    subtotal_value NUMERIC(19,4);
    discount_value NUMERIC(19,4);
    tax_value NUMERIC(19,4);
    total_value NUMERIC(19,4);
    currency_count BIGINT;
BEGIN
    IF NEW.status <> 'issued' OR OLD.status = 'issued' THEN
        RETURN NEW;
    END IF;
    SELECT COUNT(*), COUNT(DISTINCT currency),
           COALESCE(SUM(round(quantity * unit_price, 4)), 0),
           COALESCE(SUM(discount_amount), 0),
           COALESCE(SUM(tax_amount), 0),
           COALESCE(SUM(line_total), 0)
      INTO line_count, currency_count, subtotal_value, discount_value,
           tax_value, total_value
      FROM invoice_lines
     WHERE tenant_id = NEW.tenant_id AND invoice_id = NEW.id;
    IF line_count < 1 OR currency_count <> 1 OR
       subtotal_value <> NEW.subtotal OR discount_value <> NEW.discount_total OR
       tax_value <> NEW.tax_total OR total_value <> NEW.total THEN
        RAISE EXCEPTION 'Invoice totals must match at least one same-currency invoice line';
    END IF;
    IF EXISTS (
        SELECT 1 FROM invoice_lines
         WHERE tenant_id = NEW.tenant_id AND invoice_id = NEW.id
           AND currency <> NEW.currency
    ) THEN
        RAISE EXCEPTION 'Invoice line currency must match invoice currency';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER invoice_issue_totals_check
BEFORE UPDATE OF status ON invoices
FOR EACH ROW EXECUTE FUNCTION assert_invoice_issue_totals();

COMMIT;
),
    created_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    issued_at TIMESTAMPTZ,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, invoice_number),
    UNIQUE (tenant_id, idempotency_key),
    FOREIGN KEY (tenant_id, subscriber_id)
        REFERENCES subscribers (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (created_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, created_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    CHECK (due_date >= COALESCE(issue_date, due_date)),
    CHECK (
        (status = 'draft' AND invoice_number IS NULL AND issue_date IS NULL AND issued_at IS NULL)
        OR
        (status = 'issued' AND invoice_number IS NOT NULL AND issue_date IS NOT NULL AND issued_at IS NOT NULL)
    ),
    CHECK (service_period_end IS NULL OR service_period_start IS NOT NULL),
    CHECK (service_period_start IS NULL OR service_period_end >= service_period_start)
);

CREATE INDEX invoices_subscriber_created_idx
    ON invoices (tenant_id, subscriber_id, created_at DESC);
CREATE INDEX invoices_status_due_idx
    ON invoices (tenant_id, status, due_date);

CREATE TABLE invoice_lines (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    invoice_id UUID NOT NULL,
    line_number SMALLINT NOT NULL CHECK (line_number > 0),
    service_plan_id UUID,
    description_snapshot VARCHAR(500) NOT NULL,
    plan_code_snapshot VARCHAR(64),
    plan_name_snapshot VARCHAR(160),
    quantity NUMERIC(19,4) NOT NULL CHECK (quantity > 0),
    unit_price NUMERIC(19,4) NOT NULL CHECK (unit_price >= 0),
    discount_amount NUMERIC(19,4) NOT NULL DEFAULT 0 CHECK (discount_amount >= 0),
    tax_rate NUMERIC(9,6) NOT NULL DEFAULT 0 CHECK (tax_rate >= 0 AND tax_rate <= 1),
    tax_amount NUMERIC(19,4) NOT NULL DEFAULT 0 CHECK (tax_amount >= 0),
    line_total NUMERIC(19,4) NOT NULL CHECK (line_total >= 0),
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, invoice_id, line_number),
    FOREIGN KEY (tenant_id, invoice_id)
        REFERENCES invoices (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, service_plan_id)
        REFERENCES service_plans (tenant_id, id) ON DELETE RESTRICT,
    CHECK (discount_amount <= quantity * unit_price),
    CHECK (line_total = quantity * unit_price - discount_amount + tax_amount)
);

CREATE INDEX invoice_lines_invoice_idx ON invoice_lines (tenant_id, invoice_id);

CREATE FUNCTION guard_invoice_header() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.status = 'issued' THEN
            RAISE EXCEPTION 'Issued invoices cannot be deleted';
        END IF;
        RETURN OLD;
    END IF;

    IF OLD.status = 'issued' THEN
        RAISE EXCEPTION 'Issued invoices are immutable';
    END IF;

    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.subscriber_id IS DISTINCT FROM OLD.subscriber_id
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.created_at IS DISTINCT FROM OLD.created_at
       OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key THEN
        RAISE EXCEPTION 'Invoice identity fields are immutable';
    END IF;
    IF NEW.status NOT IN ('draft', 'issued') THEN
        RAISE EXCEPTION 'Invalid invoice state transition';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER invoices_header_guard
BEFORE UPDATE OR DELETE ON invoices
FOR EACH ROW EXECUTE FUNCTION guard_invoice_header();

CREATE FUNCTION guard_invoice_line_mutation() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    target_tenant UUID;
    target_invoice UUID;
    current_status VARCHAR(16);
BEGIN
    IF TG_OP = 'UPDATE'
       AND (NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
            OR NEW.invoice_id IS DISTINCT FROM OLD.invoice_id) THEN
        RAISE EXCEPTION 'Invoice lines cannot be moved between invoices';
    END IF;
    target_tenant := COALESCE(NEW.tenant_id, OLD.tenant_id);
    target_invoice := COALESCE(NEW.invoice_id, OLD.invoice_id);
    SELECT status INTO current_status
      FROM invoices
     WHERE tenant_id = target_tenant AND id = target_invoice
     FOR UPDATE;
    IF current_status IS DISTINCT FROM 'draft' THEN
        RAISE EXCEPTION 'Invoice lines may only be changed while invoice is draft';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER invoice_lines_draft_only
BEFORE INSERT OR UPDATE OR DELETE ON invoice_lines
FOR EACH ROW EXECUTE FUNCTION guard_invoice_line_mutation();

CREATE FUNCTION assert_invoice_issue_totals() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    line_count BIGINT;
    subtotal_value NUMERIC(19,4);
    discount_value NUMERIC(19,4);
    tax_value NUMERIC(19,4);
    total_value NUMERIC(19,4);
    currency_count BIGINT;
BEGIN
    IF NEW.status <> 'issued' OR OLD.status = 'issued' THEN
        RETURN NEW;
    END IF;
    SELECT COUNT(*), COUNT(DISTINCT currency),
           COALESCE(SUM(quantity * unit_price), 0),
           COALESCE(SUM(discount_amount), 0),
           COALESCE(SUM(tax_amount), 0),
           COALESCE(SUM(line_total), 0)
      INTO line_count, currency_count, subtotal_value, discount_value,
           tax_value, total_value
      FROM invoice_lines
     WHERE tenant_id = NEW.tenant_id AND invoice_id = NEW.id;
    IF line_count < 1 OR currency_count <> 1 OR
       subtotal_value <> NEW.subtotal OR discount_value <> NEW.discount_total OR
       tax_value <> NEW.tax_total OR total_value <> NEW.total THEN
        RAISE EXCEPTION 'Invoice totals must match at least one same-currency invoice line';
    END IF;
    IF EXISTS (
        SELECT 1 FROM invoice_lines
         WHERE tenant_id = NEW.tenant_id AND invoice_id = NEW.id
           AND currency <> NEW.currency
    ) THEN
        RAISE EXCEPTION 'Invoice line currency must match invoice currency';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER invoice_issue_totals_check
BEFORE UPDATE OF status ON invoices
FOR EACH ROW EXECUTE FUNCTION assert_invoice_issue_totals();

COMMIT;
),
    receivable_account_id UUID NOT NULL,
    service_revenue_account_id UUID NOT NULL,
    tax_payable_account_id UUID,
    PRIMARY KEY (tenant_id, currency),
    FOREIGN KEY (tenant_id, receivable_account_id, currency)
        REFERENCES chart_of_accounts (tenant_id, id, currency) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, service_revenue_account_id, currency)
        REFERENCES chart_of_accounts (tenant_id, id, currency) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, tax_payable_account_id, currency)
        REFERENCES chart_of_accounts (tenant_id, id, currency) ON DELETE RESTRICT,
    CHECK (receivable_account_id <> service_revenue_account_id),
    CHECK (tax_payable_account_id IS NULL OR
           (tax_payable_account_id <> receivable_account_id
            AND tax_payable_account_id <> service_revenue_account_id))
);

CREATE INDEX invoice_lines_invoice_idx ON invoice_lines (tenant_id, invoice_id);

CREATE FUNCTION guard_invoice_header() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'draft' OR NEW.invoice_number IS NOT NULL
           OR NEW.issue_date IS NOT NULL OR NEW.issued_at IS NOT NULL THEN
            RAISE EXCEPTION 'Invoices must be created as drafts';
        END IF;
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF OLD.status = 'issued' THEN
            RAISE EXCEPTION 'Issued invoices cannot be deleted';
        END IF;
        RETURN OLD;
    END IF;

    IF OLD.status = 'issued' THEN
        RAISE EXCEPTION 'Issued invoices are immutable';
    END IF;

    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.subscriber_id IS DISTINCT FROM OLD.subscriber_id
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.created_at IS DISTINCT FROM OLD.created_at
       OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key THEN
        RAISE EXCEPTION 'Invoice identity fields are immutable';
    END IF;
    IF NEW.status NOT IN ('draft', 'issued') THEN
        RAISE EXCEPTION 'Invalid invoice state transition';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER invoices_header_guard
BEFORE INSERT OR UPDATE OR DELETE ON invoices
FOR EACH ROW EXECUTE FUNCTION guard_invoice_header();

CREATE FUNCTION guard_invoice_line_mutation() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    target_tenant UUID;
    target_invoice UUID;
    current_status VARCHAR(16);
BEGIN
    IF TG_OP = 'UPDATE'
       AND (NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
            OR NEW.invoice_id IS DISTINCT FROM OLD.invoice_id) THEN
        RAISE EXCEPTION 'Invoice lines cannot be moved between invoices';
    END IF;
    target_tenant := COALESCE(NEW.tenant_id, OLD.tenant_id);
    target_invoice := COALESCE(NEW.invoice_id, OLD.invoice_id);
    SELECT status INTO current_status
      FROM invoices
     WHERE tenant_id = target_tenant AND id = target_invoice
     FOR UPDATE;
    IF current_status IS DISTINCT FROM 'draft' THEN
        RAISE EXCEPTION 'Invoice lines may only be changed while invoice is draft';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER invoice_lines_draft_only
BEFORE INSERT OR UPDATE OR DELETE ON invoice_lines
FOR EACH ROW EXECUTE FUNCTION guard_invoice_line_mutation();

CREATE FUNCTION assert_invoice_issue_totals() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    line_count BIGINT;
    subtotal_value NUMERIC(19,4);
    discount_value NUMERIC(19,4);
    tax_value NUMERIC(19,4);
    total_value NUMERIC(19,4);
    currency_count BIGINT;
BEGIN
    IF NEW.status <> 'issued' OR OLD.status = 'issued' THEN
        RETURN NEW;
    END IF;
    SELECT COUNT(*), COUNT(DISTINCT currency),
           COALESCE(SUM(round(quantity * unit_price, 4)), 0),
           COALESCE(SUM(discount_amount), 0),
           COALESCE(SUM(tax_amount), 0),
           COALESCE(SUM(line_total), 0)
      INTO line_count, currency_count, subtotal_value, discount_value,
           tax_value, total_value
      FROM invoice_lines
     WHERE tenant_id = NEW.tenant_id AND invoice_id = NEW.id;
    IF line_count < 1 OR currency_count <> 1 OR
       subtotal_value <> NEW.subtotal OR discount_value <> NEW.discount_total OR
       tax_value <> NEW.tax_total OR total_value <> NEW.total THEN
        RAISE EXCEPTION 'Invoice totals must match at least one same-currency invoice line';
    END IF;
    IF EXISTS (
        SELECT 1 FROM invoice_lines
         WHERE tenant_id = NEW.tenant_id AND invoice_id = NEW.id
           AND currency <> NEW.currency
    ) THEN
        RAISE EXCEPTION 'Invoice line currency must match invoice currency';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER invoice_issue_totals_check
BEFORE UPDATE OF status ON invoices
FOR EACH ROW EXECUTE FUNCTION assert_invoice_issue_totals();

COMMIT;
),
    created_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    issued_at TIMESTAMPTZ,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, invoice_number),
    UNIQUE (tenant_id, idempotency_key),
    FOREIGN KEY (tenant_id, subscriber_id)
        REFERENCES subscribers (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (created_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, created_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    CHECK (due_date >= COALESCE(issue_date, due_date)),
    CHECK (
        (status = 'draft' AND invoice_number IS NULL AND issue_date IS NULL AND issued_at IS NULL)
        OR
        (status = 'issued' AND invoice_number IS NOT NULL AND issue_date IS NOT NULL AND issued_at IS NOT NULL)
    ),
    CHECK (service_period_end IS NULL OR service_period_start IS NOT NULL),
    CHECK (service_period_start IS NULL OR service_period_end >= service_period_start)
);

CREATE INDEX invoices_subscriber_created_idx
    ON invoices (tenant_id, subscriber_id, created_at DESC);
CREATE INDEX invoices_status_due_idx
    ON invoices (tenant_id, status, due_date);

CREATE TABLE invoice_lines (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    invoice_id UUID NOT NULL,
    line_number SMALLINT NOT NULL CHECK (line_number > 0),
    service_plan_id UUID,
    description_snapshot VARCHAR(500) NOT NULL,
    plan_code_snapshot VARCHAR(64),
    plan_name_snapshot VARCHAR(160),
    quantity NUMERIC(19,4) NOT NULL CHECK (quantity > 0),
    unit_price NUMERIC(19,4) NOT NULL CHECK (unit_price >= 0),
    discount_amount NUMERIC(19,4) NOT NULL DEFAULT 0 CHECK (discount_amount >= 0),
    tax_rate NUMERIC(9,6) NOT NULL DEFAULT 0 CHECK (tax_rate >= 0 AND tax_rate <= 1),
    tax_amount NUMERIC(19,4) NOT NULL DEFAULT 0 CHECK (tax_amount >= 0),
    line_total NUMERIC(19,4) NOT NULL CHECK (line_total >= 0),
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, invoice_id, line_number),
    FOREIGN KEY (tenant_id, invoice_id)
        REFERENCES invoices (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, service_plan_id)
        REFERENCES service_plans (tenant_id, id) ON DELETE RESTRICT,
    CHECK (discount_amount <= quantity * unit_price),
    CHECK (line_total = quantity * unit_price - discount_amount + tax_amount)
);

CREATE INDEX invoice_lines_invoice_idx ON invoice_lines (tenant_id, invoice_id);

CREATE FUNCTION guard_invoice_header() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.status = 'issued' THEN
            RAISE EXCEPTION 'Issued invoices cannot be deleted';
        END IF;
        RETURN OLD;
    END IF;

    IF OLD.status = 'issued' THEN
        RAISE EXCEPTION 'Issued invoices are immutable';
    END IF;

    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.subscriber_id IS DISTINCT FROM OLD.subscriber_id
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.created_at IS DISTINCT FROM OLD.created_at
       OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key THEN
        RAISE EXCEPTION 'Invoice identity fields are immutable';
    END IF;
    IF NEW.status NOT IN ('draft', 'issued') THEN
        RAISE EXCEPTION 'Invalid invoice state transition';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER invoices_header_guard
BEFORE UPDATE OR DELETE ON invoices
FOR EACH ROW EXECUTE FUNCTION guard_invoice_header();

CREATE FUNCTION guard_invoice_line_mutation() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    target_tenant UUID;
    target_invoice UUID;
    current_status VARCHAR(16);
BEGIN
    IF TG_OP = 'UPDATE'
       AND (NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
            OR NEW.invoice_id IS DISTINCT FROM OLD.invoice_id) THEN
        RAISE EXCEPTION 'Invoice lines cannot be moved between invoices';
    END IF;
    target_tenant := COALESCE(NEW.tenant_id, OLD.tenant_id);
    target_invoice := COALESCE(NEW.invoice_id, OLD.invoice_id);
    SELECT status INTO current_status
      FROM invoices
     WHERE tenant_id = target_tenant AND id = target_invoice
     FOR UPDATE;
    IF current_status IS DISTINCT FROM 'draft' THEN
        RAISE EXCEPTION 'Invoice lines may only be changed while invoice is draft';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER invoice_lines_draft_only
BEFORE INSERT OR UPDATE OR DELETE ON invoice_lines
FOR EACH ROW EXECUTE FUNCTION guard_invoice_line_mutation();

CREATE FUNCTION assert_invoice_issue_totals() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    line_count BIGINT;
    subtotal_value NUMERIC(19,4);
    discount_value NUMERIC(19,4);
    tax_value NUMERIC(19,4);
    total_value NUMERIC(19,4);
    currency_count BIGINT;
BEGIN
    IF NEW.status <> 'issued' OR OLD.status = 'issued' THEN
        RETURN NEW;
    END IF;
    SELECT COUNT(*), COUNT(DISTINCT currency),
           COALESCE(SUM(quantity * unit_price), 0),
           COALESCE(SUM(discount_amount), 0),
           COALESCE(SUM(tax_amount), 0),
           COALESCE(SUM(line_total), 0)
      INTO line_count, currency_count, subtotal_value, discount_value,
           tax_value, total_value
      FROM invoice_lines
     WHERE tenant_id = NEW.tenant_id AND invoice_id = NEW.id;
    IF line_count < 1 OR currency_count <> 1 OR
       subtotal_value <> NEW.subtotal OR discount_value <> NEW.discount_total OR
       tax_value <> NEW.tax_total OR total_value <> NEW.total THEN
        RAISE EXCEPTION 'Invoice totals must match at least one same-currency invoice line';
    END IF;
    IF EXISTS (
        SELECT 1 FROM invoice_lines
         WHERE tenant_id = NEW.tenant_id AND invoice_id = NEW.id
           AND currency <> NEW.currency
    ) THEN
        RAISE EXCEPTION 'Invoice line currency must match invoice currency';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER invoice_issue_totals_check
BEFORE UPDATE OF status ON invoices
FOR EACH ROW EXECUTE FUNCTION assert_invoice_issue_totals();

COMMIT;
