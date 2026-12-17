-- Tenant-scoped recurring accounting report schedules and durable delivery queue.
BEGIN;

CREATE TABLE accounting_report_schedules (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    recipient_user_id UUID NOT NULL,
    created_by_user_id UUID NOT NULL,
    report_type VARCHAR(32) NOT NULL CHECK (report_type IN (
        'balance_sheet', 'income_statement', 'cash_flow_statement'
    )),
    frequency VARCHAR(12) NOT NULL CHECK (frequency IN ('daily', 'weekly', 'monthly')),
    send_time TIME NOT NULL,
    timezone VARCHAR(64) NOT NULL,
    weekday SMALLINT,
    month_day SMALLINT,
    report_format VARCHAR(8) NOT NULL DEFAULT 'xlsx' CHECK (report_format = 'xlsx'),
    is_active BOOLEAN NOT NULL DEFAULT true,
    next_run_at TIMESTAMPTZ NOT NULL,
    last_run_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT accounting_report_schedule_tenant_id_unique UNIQUE (id, tenant_id),
    CONSTRAINT accounting_report_schedule_recipient_membership_fk
        FOREIGN KEY (tenant_id, recipient_user_id)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    CONSTRAINT accounting_report_schedule_creator_membership_fk
        FOREIGN KEY (tenant_id, created_by_user_id)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    CONSTRAINT accounting_report_schedule_weekday_check
        CHECK (
            (frequency = 'weekly' AND weekday BETWEEN 0 AND 6)
            OR (frequency <> 'weekly' AND weekday IS NULL)
        ),
    CONSTRAINT accounting_report_schedule_month_day_check
        CHECK (
            (frequency = 'monthly' AND month_day BETWEEN 1 AND 28)
            OR (frequency <> 'monthly' AND month_day IS NULL)
        )
);

CREATE INDEX accounting_report_schedules_due_idx
    ON accounting_report_schedules (next_run_at, id) WHERE is_active = true;

CREATE TABLE accounting_report_deliveries (
    id UUID PRIMARY KEY,
    schedule_id UUID NOT NULL,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    recipient_user_id UUID NOT NULL,
    report_type VARCHAR(32) NOT NULL CHECK (report_type IN (
        'balance_sheet', 'income_statement', 'cash_flow_statement'
    )),
    report_format VARCHAR(8) NOT NULL CHECK (report_format = 'xlsx'),
    scheduled_for TIMESTAMPTZ NOT NULL,
    date_from DATE,
    date_to DATE,
    as_of DATE,
    status VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'processing', 'delivered', 'dead_letter')),
    attempts SMALLINT NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 20),
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    lease_token UUID,
    lease_expires_at TIMESTAMPTZ,
    delivered_at TIMESTAMPTZ,
    last_error_code VARCHAR(80),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT accounting_report_delivery_schedule_tenant_fk
        FOREIGN KEY (schedule_id, tenant_id)
        REFERENCES accounting_report_schedules (id, tenant_id) ON DELETE RESTRICT,
    CONSTRAINT accounting_report_delivery_recipient_membership_fk
        FOREIGN KEY (tenant_id, recipient_user_id)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    CONSTRAINT accounting_report_delivery_schedule_occurrence_unique
        UNIQUE (schedule_id, scheduled_for),
    CONSTRAINT accounting_report_delivery_period_check CHECK (
        (report_type = 'balance_sheet' AND as_of IS NOT NULL
            AND date_from IS NULL AND date_to IS NULL)
        OR
        (report_type IN ('income_statement', 'cash_flow_statement')
            AND as_of IS NULL AND date_from IS NOT NULL AND date_to IS NOT NULL
            AND date_from <= date_to)
    ),
    CONSTRAINT accounting_report_delivery_lease_pair_check
        CHECK (
            (lease_token IS NULL) = (lease_expires_at IS NULL)
            AND ((status = 'processing') = (lease_token IS NOT NULL))
        ),
    CONSTRAINT accounting_report_delivery_delivered_pair_check
        CHECK ((status = 'delivered') = (delivered_at IS NOT NULL))
);

CREATE INDEX accounting_report_deliveries_tenant_history_idx
    ON accounting_report_deliveries (tenant_id, scheduled_for DESC, id DESC);
CREATE INDEX accounting_report_deliveries_pending_idx
    ON accounting_report_deliveries (next_attempt_at, created_at)
    WHERE status = 'pending';
CREATE INDEX accounting_report_deliveries_lease_idx
    ON accounting_report_deliveries (lease_expires_at, created_at)
    WHERE status = 'processing';

COMMIT;
