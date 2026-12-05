-- Immutable payment and refund receipt snapshots with tenant/year numbering.
BEGIN;

CREATE TABLE receipt_number_counters (
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    numbering_year SMALLINT NOT NULL CHECK (numbering_year BETWEEN 2000 AND 9999),
    next_value BIGINT NOT NULL DEFAULT 1 CHECK (next_value > 0),
    PRIMARY KEY (tenant_id, numbering_year)
);

CREATE TABLE receipts (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    receipt_number VARCHAR(40) NOT NULL,
    source_type VARCHAR(16) NOT NULL CHECK (source_type IN ('payment', 'refund')),
    payment_id UUID NOT NULL,
    refund_id UUID,
    subscriber_id UUID NOT NULL,
    amount NUMERIC(19,4) NOT NULL CHECK (amount > 0),
    currency CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    channel VARCHAR(32) NOT NULL
        CHECK (channel IN ('cash', 'bank_transfer', 'mobile_financial_service', 'gateway')),
    provider VARCHAR(64),
    external_transaction_id VARCHAR(160),
    source_reference VARCHAR(160) NOT NULL
        CHECK (length(btrim(source_reference)) BETWEEN 1 AND 160),
    source_reason VARCHAR(500) NOT NULL
        CHECK (length(btrim(source_reason)) BETWEEN 1 AND 500),
    subscriber_name_snapshot VARCHAR(160) NOT NULL
        CHECK (length(btrim(subscriber_name_snapshot)) BETWEEN 1 AND 160),
    subscriber_username_snapshot VARCHAR(128) NOT NULL
        CHECK (length(btrim(subscriber_username_snapshot)) BETWEEN 1 AND 128),
    payer_name_snapshot VARCHAR(160),
    source_occurred_at TIMESTAMPTZ NOT NULL,
    issued_at TIMESTAMPTZ NOT NULL,
    issued_by UUID NOT NULL,
    journal_entry_id UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, receipt_number),
    FOREIGN KEY (tenant_id, payment_id)
        REFERENCES payments (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, refund_id)
        REFERENCES payment_refunds (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, subscriber_id)
        REFERENCES subscribers (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, journal_entry_id)
        REFERENCES journal_entries (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (issued_by)
        REFERENCES operator_users (id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, issued_by)
        REFERENCES operator_tenant_memberships (tenant_id, user_id) ON DELETE RESTRICT,
    CHECK ((provider IS NULL AND external_transaction_id IS NULL)
        OR (provider IS NOT NULL AND external_transaction_id IS NOT NULL)),
    CHECK (
        (source_type = 'payment' AND refund_id IS NULL)
        OR
        (source_type = 'refund' AND refund_id IS NOT NULL)
    )
);

CREATE UNIQUE INDEX receipts_payment_source_unique
    ON receipts (tenant_id, payment_id)
    WHERE source_type = 'payment';
CREATE UNIQUE INDEX receipts_refund_source_unique
    ON receipts (tenant_id, refund_id)
    WHERE source_type = 'refund';
CREATE INDEX receipts_subscriber_issued_idx
    ON receipts (tenant_id, subscriber_id, issued_at DESC, id);

CREATE FUNCTION guard_receipt_insert() RETURNS TRIGGER
LANGUAGE plpgsql AS $receipt_guard$
DECLARE
    source_payment_id UUID;
    source_subscriber_id UUID;
    source_amount NUMERIC(19,4);
    source_currency CHAR(3);
    source_channel VARCHAR(32);
    source_provider VARCHAR(64);
    source_external_transaction_id VARCHAR(160);
    source_reference VARCHAR(160);
    source_reason VARCHAR(500);
    source_occurred_at TIMESTAMPTZ;
    source_journal_id UUID;
    source_payer_name VARCHAR(160);
    source_journal_status VARCHAR(16);
BEGIN
    IF NEW.source_type = 'payment' THEN
        source_payment_id := NEW.payment_id;
        IF NEW.refund_id IS NOT NULL THEN
            RAISE EXCEPTION 'Payment receipt cannot reference a refund';
        END IF;
        SELECT subscriber_id, amount, currency, channel, provider,
               external_transaction_id, reference, reason, received_at,
               journal_entry_id, payer_name
          INTO source_subscriber_id, source_amount, source_currency, source_channel,
               source_provider, source_external_transaction_id, source_reference,
               source_reason, source_occurred_at, source_journal_id, source_payer_name
          FROM payments
         WHERE tenant_id = NEW.tenant_id AND id = NEW.payment_id;
    ELSE
        SELECT payment_id, amount, currency, refund_channel, external_reference,
               reason, refunded_at, journal_entry_id
          INTO source_payment_id, source_amount, source_currency, source_channel,
               source_reference, source_reason, source_occurred_at, source_journal_id
          FROM payment_refunds
         WHERE tenant_id = NEW.tenant_id AND id = NEW.refund_id;
        SELECT subscriber_id, payer_name, provider, external_transaction_id
          INTO source_subscriber_id, source_payer_name, source_provider,
               source_external_transaction_id
          FROM payments
         WHERE tenant_id = NEW.tenant_id AND id = source_payment_id;
    END IF;

    IF source_subscriber_id IS NULL OR NEW.payment_id <> source_payment_id THEN
        RAISE EXCEPTION 'Receipt source not found in the active tenant';
    END IF;
    IF NEW.subscriber_id <> source_subscriber_id
       OR NEW.amount <> source_amount
       OR NEW.currency <> source_currency
       OR NEW.channel <> source_channel
       OR NEW.provider IS DISTINCT FROM source_provider
       OR NEW.external_transaction_id IS DISTINCT FROM source_external_transaction_id
       OR NEW.source_reference <> source_reference
       OR NEW.source_reason <> source_reason
       OR NEW.source_occurred_at <> source_occurred_at
       OR NEW.issued_at < source_occurred_at
       OR NEW.journal_entry_id <> source_journal_id
       OR NEW.payer_name_snapshot IS DISTINCT FROM source_payer_name THEN
        RAISE EXCEPTION 'Receipt snapshot does not match its immutable source event';
    END IF;

    SELECT status INTO source_journal_status
      FROM journal_entries
     WHERE tenant_id = NEW.tenant_id AND id = NEW.journal_entry_id;
    IF source_journal_status <> 'posted' THEN
        RAISE EXCEPTION 'Receipt requires a posted source journal';
    END IF;
    RETURN NEW;
END;
$receipt_guard$;

CREATE TRIGGER receipts_insert_guard
BEFORE INSERT ON receipts
FOR EACH ROW EXECUTE FUNCTION guard_receipt_insert();

CREATE FUNCTION prevent_receipt_history_mutation() RETURNS TRIGGER
LANGUAGE plpgsql AS $receipt_immutable$
BEGIN
    RAISE EXCEPTION 'Receipt history is append-only';
END;
$receipt_immutable$;

CREATE TRIGGER receipts_append_only
BEFORE UPDATE OR DELETE ON receipts
FOR EACH ROW EXECUTE FUNCTION prevent_receipt_history_mutation();

COMMIT;
