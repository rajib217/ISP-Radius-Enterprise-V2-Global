-- Durable tenant-scoped payment gateway reconciliation queue with fenced leases.
BEGIN;

ALTER TABLE payment_intents
    ADD CONSTRAINT payment_intents_reconciliation_binding_unique
    UNIQUE (tenant_id, id, provider, gateway_account_key);

CREATE TABLE payment_gateway_reconciliation_jobs (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    payment_intent_id UUID NOT NULL,
    provider VARCHAR(64) NOT NULL,
    gateway_account_key VARCHAR(64) NOT NULL,
    request_key VARCHAR(128) NOT NULL,
    reason VARCHAR(32) NOT NULL CHECK (reason IN (
        'callback_pending', 'checkout_unknown', 'stale_intent',
        'operator_requested', 'provider_report'
    )),
    status VARCHAR(20) NOT NULL DEFAULT 'queued' CHECK (status IN (
        'queued', 'leased', 'retry_wait', 'completed',
        'review_required', 'dead_letter', 'cancelled'
    )),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 100),
    max_attempts INTEGER NOT NULL DEFAULT 8 CHECK (max_attempts BETWEEN 1 AND 100),
    available_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    lease_owner UUID,
    lease_token UUID,
    lease_generation BIGINT NOT NULL DEFAULT 0 CHECK (lease_generation >= 0),
    lease_expires_at TIMESTAMPTZ,
    lease_started_at TIMESTAMPTZ,
    last_outcome VARCHAR(32),
    last_error_code VARCHAR(64),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, request_key),
    FOREIGN KEY (tenant_id, payment_intent_id, provider, gateway_account_key)
        REFERENCES payment_intents (tenant_id, id, provider, gateway_account_key)
        ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, provider, gateway_account_key)
        REFERENCES payment_gateway_accounts (tenant_id, provider, account_key)
        ON DELETE RESTRICT,
    CHECK (
        (status = 'leased' AND lease_owner IS NOT NULL AND lease_token IS NOT NULL
         AND lease_expires_at IS NOT NULL AND lease_started_at IS NOT NULL)
        OR
        (status <> 'leased' AND lease_owner IS NULL AND lease_token IS NULL
         AND lease_expires_at IS NULL AND lease_started_at IS NULL)
    ),
    CHECK (
        (status IN ('completed', 'review_required', 'dead_letter', 'cancelled')
         AND completed_at IS NOT NULL)
        OR
        (status IN ('queued', 'leased', 'retry_wait') AND completed_at IS NULL)
    )
);

CREATE INDEX payment_gateway_reconciliation_claim_idx
    ON payment_gateway_reconciliation_jobs (available_at, created_at)
    WHERE status IN ('queued', 'retry_wait');
CREATE INDEX payment_gateway_reconciliation_expired_lease_idx
    ON payment_gateway_reconciliation_jobs (lease_expires_at)
    WHERE status = 'leased';
CREATE INDEX payment_gateway_reconciliation_tenant_status_idx
    ON payment_gateway_reconciliation_jobs (tenant_id, status, created_at DESC);

CREATE TABLE payment_gateway_reconciliation_attempts (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    job_id UUID NOT NULL,
    attempt_number INTEGER NOT NULL CHECK (attempt_number BETWEEN 1 AND 100),
    lease_generation BIGINT NOT NULL CHECK (lease_generation > 0),
    outcome VARCHAR(32) NOT NULL CHECK (outcome IN (
        'confirmed', 'pending', 'failed', 'cancelled', 'unknown',
        'review_required', 'provider_unavailable', 'unsupported'
    )),
    provider_status VARCHAR(64),
    error_code VARCHAR(64),
    correlation_id VARCHAR(128),
    started_at TIMESTAMPTZ NOT NULL,
    finished_at TIMESTAMPTZ NOT NULL,
    UNIQUE (tenant_id, job_id, attempt_number),
    FOREIGN KEY (tenant_id, job_id)
        REFERENCES payment_gateway_reconciliation_jobs (tenant_id, id) ON DELETE RESTRICT,
    CHECK (finished_at >= started_at)
);

CREATE FUNCTION guard_payment_gateway_reconciliation_job()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Payment gateway reconciliation jobs cannot be deleted';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.payment_intent_id IS DISTINCT FROM OLD.payment_intent_id
       OR NEW.provider IS DISTINCT FROM OLD.provider
       OR NEW.gateway_account_key IS DISTINCT FROM OLD.gateway_account_key
       OR NEW.request_key IS DISTINCT FROM OLD.request_key
       OR NEW.reason IS DISTINCT FROM OLD.reason
       OR NEW.max_attempts IS DISTINCT FROM OLD.max_attempts
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'Payment gateway reconciliation job identity is immutable';
    END IF;
    IF OLD.status IN ('completed', 'review_required', 'dead_letter', 'cancelled')
       AND NEW IS DISTINCT FROM OLD THEN
        RAISE EXCEPTION 'Terminal payment gateway reconciliation jobs are immutable';
    END IF;
    IF OLD.status = 'leased'
       AND NEW.status = 'leased'
       AND NEW.lease_generation = OLD.lease_generation
       AND NEW.lease_token IS DISTINCT FROM OLD.lease_token THEN
        RAISE EXCEPTION 'A lease token cannot change without a new generation';
    END IF;
    IF OLD.status IN ('queued', 'retry_wait')
       AND NEW.status NOT IN ('queued', 'retry_wait', 'leased', 'cancelled') THEN
        RAISE EXCEPTION 'Invalid payment reconciliation queue transition';
    END IF;
    IF OLD.status = 'leased'
       AND NEW.status NOT IN (
           'leased', 'retry_wait', 'completed', 'review_required', 'dead_letter', 'cancelled'
       ) THEN
        RAISE EXCEPTION 'Invalid leased payment reconciliation transition';
    END IF;
    IF NEW.status = 'leased' AND OLD.status <> 'leased'
       AND NEW.lease_generation <> OLD.lease_generation + 1 THEN
        RAISE EXCEPTION 'A new lease must increment its fencing generation';
    END IF;
    IF OLD.status = 'leased' AND NEW.status <> 'leased'
       AND NEW.lease_generation <> OLD.lease_generation THEN
        RAISE EXCEPTION 'Lease generation is immutable after claim';
    END IF;
    NEW.updated_at := now();
    RETURN NEW;
END;
$$;

CREATE TRIGGER payment_gateway_reconciliation_job_guard
BEFORE UPDATE OR DELETE ON payment_gateway_reconciliation_jobs
FOR EACH ROW EXECUTE FUNCTION guard_payment_gateway_reconciliation_job();

CREATE FUNCTION guard_payment_gateway_reconciliation_attempt()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Payment gateway reconciliation attempt history is append-only';
END;
$$;

CREATE TRIGGER payment_gateway_reconciliation_attempt_guard
BEFORE UPDATE OR DELETE ON payment_gateway_reconciliation_attempts
FOR EACH ROW EXECUTE FUNCTION guard_payment_gateway_reconciliation_attempt();

COMMIT;
