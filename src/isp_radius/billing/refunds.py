"""Tenant-scoped manual recording of refunds from unallocated customer credit."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from uuid import UUID, uuid4

import psycopg

_MONEY = Decimal("0.0001")
_REFUND_CHANNELS = {"cash", "bank_transfer", "mobile_financial_service", "gateway"}


def _money(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
        raise ValueError("refund amount must be a finite positive Decimal")
    if value >= Decimal(1000000000000000):
        raise ValueError("refund amount exceeds NUMERIC(19,4) capacity")
    try:
        result = value.quantize(_MONEY, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError("refund amount exceeds NUMERIC(19,4) capacity") from exc
    if result <= 0:
        raise ValueError("refund amount must remain positive at four-decimal precision")
    return result


def _aware(value: datetime, field: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")
    return value


def _digest(payload: dict[str, object]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _refund_accounts(
    connection: psycopg.Connection, *, tenant_id: str, payment_id: str
) -> tuple[str, str, str]:
    rows = connection.execute(
        """
        SELECT settlement.id, settlement.account_type, settlement.is_active,
               customer_credit.id, customer_credit.account_type, customer_credit.is_active,
               payment.currency
          FROM payments payment
          JOIN journal_entries source_journal
            ON source_journal.tenant_id = payment.tenant_id
           AND source_journal.id = payment.journal_entry_id
           AND source_journal.status = 'posted'
          JOIN journal_lines source_debit
            ON source_debit.tenant_id = payment.tenant_id
           AND source_debit.journal_entry_id = payment.journal_entry_id
           AND source_debit.side = 'debit'
           AND source_debit.amount = payment.amount
           AND source_debit.currency = payment.currency
          JOIN chart_of_accounts settlement
            ON settlement.tenant_id = payment.tenant_id
           AND settlement.id = source_debit.account_id
           AND settlement.currency = payment.currency
          JOIN journal_lines source_credit
            ON source_credit.tenant_id = payment.tenant_id
           AND source_credit.journal_entry_id = payment.journal_entry_id
           AND source_credit.side = 'credit'
           AND source_credit.amount = payment.amount
           AND source_credit.currency = payment.currency
          JOIN chart_of_accounts customer_credit
            ON customer_credit.tenant_id = payment.tenant_id
           AND customer_credit.id = source_credit.account_id
           AND customer_credit.currency = payment.currency
         WHERE payment.tenant_id = %s AND payment.id = %s
        """,
        (tenant_id, payment_id),
    ).fetchall()
    if len(rows) != 1:
        raise ValueError("original payment must have one exact posted settlement journal")
    row = rows[0]
    if row[1] != "asset" or not row[2]:
        raise ValueError("original settlement account must be an active asset account")
    if row[4] != "liability" or not row[5]:
        raise ValueError("original customer-credit account must be an active liability account")
    return str(row[0]), str(row[3]), str(row[6])


def _post_refund_journal(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    refund_id: str,
    payment_id: str,
    amount: Decimal,
    currency: str,
    settlement_account_id: str,
    customer_credit_account_id: str,
    refunded_at: datetime,
) -> str:
    journal_id = str(uuid4())
    reference = f"REFUND-{refund_id}"
    connection.execute(
        """
        INSERT INTO journal_entries (
            id, tenant_id, reference, description, effective_at, status
        ) VALUES (%s, %s, %s, %s, %s, 'draft')
        """,
        (
            journal_id, tenant_id, reference,
            f"Refund recorded for payment {payment_id}", refunded_at,
        ),
    )
    for line_number, (account_id, side, memo) in enumerate(
        (
            (customer_credit_account_id, "debit", "Reduce customer credit for refund"),
            (
                settlement_account_id,
                "credit",
                "Record refund paid from original settlement account",
            ),
        ),
        start=1,
    ):
        connection.execute(
            """
            INSERT INTO journal_lines (
                id, tenant_id, journal_entry_id, account_id,
                line_number, side, amount, currency, memo
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                str(uuid4()), tenant_id, journal_id, account_id,
                line_number, side, amount, currency, memo,
            ),
        )
    connection.execute(
        "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
        (tenant_id, journal_id),
    )
    return journal_id


def record_manual_refund(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    payment_id: str,
    created_by: str,
    idempotency_key: str,
    amount: Decimal,
    refund_channel: str,
    external_reference: str,
    reason: str,
    refunded_at: datetime,
    approval_request_id: str,
) -> dict[str, object]:
    """Record a refund that has already been paid out through the original channel.

    This function does not initiate a bank, cash, MFS or gateway transfer.
    The caller owns the PostgreSQL transaction.
    """
    tenant_id, payment_id, created_by, approval_request_id = (
        str(UUID(tenant_id)), str(UUID(payment_id)), str(UUID(created_by)),
        str(UUID(approval_request_id)),
    )
    amount = _money(amount)
    refunded_at = _aware(refunded_at, "refunded_at")
    if refunded_at > datetime.now(UTC) + timedelta(minutes=5):
        raise ValueError("refunded_at cannot be in the future")
    if refund_channel not in _REFUND_CHANNELS:
        raise ValueError("unsupported refund channel")
    if not isinstance(external_reference, str) or not 1 <= len(external_reference.strip()) <= 160:
        raise ValueError("external refund reference is required")
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
        raise ValueError("refund reason must contain 3 to 500 characters")
    if not isinstance(idempotency_key, str) or not 8 <= len(idempotency_key.strip()) <= 128:
        raise ValueError("idempotency_key must contain 8 to 128 nonblank characters")

    idempotency_key = idempotency_key.strip()
    external_reference = external_reference.strip()
    reason = reason.strip()
    payload = {
        "tenant_id": tenant_id,
        "payment_id": payment_id,
        "created_by": created_by,
        "amount": str(amount),
        "refund_channel": refund_channel,
        "external_reference": external_reference,
        "reason": reason,
        "refunded_at": refunded_at.isoformat(),
    }
    request_digest = _digest(payload)
    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"payment-refund:{tenant_id}:{idempotency_key}",),
    )
    existing = connection.execute(
        """
        SELECT id, request_digest FROM payment_refunds
         WHERE tenant_id = %s AND idempotency_key = %s
        """,
        (tenant_id, idempotency_key),
    ).fetchone()
    if existing is not None:
        if existing[1] != request_digest:
            raise ValueError("idempotency_key was already used for a different refund")
        return get_payment_refund(
            connection, tenant_id=tenant_id, refund_id=str(existing[0])
        )

    payment = connection.execute(
        """
        SELECT amount, currency, channel, confirmed_at
          FROM payments
         WHERE tenant_id = %s AND id = %s
         FOR UPDATE
        """,
        (tenant_id, payment_id),
    ).fetchone()
    if payment is None:
        raise LookupError("payment not found in the active tenant")
    payment_amount, currency, payment_channel, payment_confirmed_at = payment
    if refunded_at < payment_confirmed_at:
        raise ValueError("refunded_at cannot precede payment confirmation")
    if refund_channel != payment_channel:
        raise ValueError("refund channel must match the original payment channel")

    balances = connection.execute(
        """
        SELECT
            COALESCE((
                SELECT SUM(a.amount) FROM payment_allocations a
                 WHERE a.tenant_id = %s AND a.payment_id = %s
            ), 0) - COALESCE((
                SELECT SUM(r.amount)
                  FROM payment_allocation_reversals r
                  JOIN payment_allocations a
                    ON a.tenant_id = r.tenant_id AND a.id = r.allocation_id
                 WHERE a.tenant_id = %s AND a.payment_id = %s
            ), 0),
            COALESCE((
                SELECT SUM(amount) FROM payment_refunds
                 WHERE tenant_id = %s AND payment_id = %s
            ), 0)
        """,
        (tenant_id, payment_id, tenant_id, payment_id, tenant_id, payment_id),
    ).fetchone()
    available_credit = payment_amount - balances[0] - balances[1]
    if amount > available_credit:
        raise ValueError("refund exceeds available unallocated customer credit")

    settlement_account_id, customer_credit_account_id, source_currency = _refund_accounts(
        connection, tenant_id=tenant_id, payment_id=payment_id
    )
    if source_currency != currency:
        raise ValueError("original payment journal currency does not match payment")

    refund_id = str(uuid4())
    journal_id = _post_refund_journal(
        connection,
        tenant_id=tenant_id,
        refund_id=refund_id,
        payment_id=payment_id,
        amount=amount,
        currency=currency,
        settlement_account_id=settlement_account_id,
        customer_credit_account_id=customer_credit_account_id,
        refunded_at=refunded_at,
    )
    connection.execute(
        """
        INSERT INTO payment_refunds (
            id, tenant_id, payment_id, amount, currency, refund_channel,
            external_reference, reason, refunded_at, idempotency_key,
            request_digest, created_by, journal_entry_id, approval_request_id
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            refund_id, tenant_id, payment_id, amount, currency, refund_channel,
            external_reference, reason, refunded_at, idempotency_key,
            request_digest, created_by, journal_id, approval_request_id,
        ),
    )
    connection.execute(
        """UPDATE payment_refund_approval_requests
              SET status='recorded', recorded_at=now()
            WHERE tenant_id=%s AND id=%s AND status='approved'""",
        (tenant_id, approval_request_id),
    )
    connection.execute(
        """INSERT INTO payment_refund_approval_events
           (id,tenant_id,request_id,actor_user_id,action)
           VALUES (%s,%s,%s,%s,'recorded')""",
        (str(uuid4()), tenant_id, approval_request_id, created_by),
    )
    return get_payment_refund(connection, tenant_id=tenant_id, refund_id=refund_id)


def get_payment_refund(
    connection: psycopg.Connection, *, tenant_id: str, refund_id: str
) -> dict[str, object]:
    row = connection.execute(
        """
        SELECT id, payment_id, amount, currency, refund_channel, external_reference,
               reason, refunded_at, created_by, journal_entry_id, created_at, approval_request_id
          FROM payment_refunds
         WHERE tenant_id = %s AND id = %s
        """,
        (str(UUID(tenant_id)), str(UUID(refund_id))),
    ).fetchone()
    if row is None:
        raise LookupError("payment refund not found in the active tenant")
    keys = (
        "id", "payment_id", "amount", "currency", "refund_channel",
        "external_reference", "reason", "refunded_at", "created_by",
        "journal_entry_id", "created_at", "approval_request_id",
    )
    return dict(zip(keys, row, strict=True))


def list_payment_refunds(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    payment_id: str,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, object]:
    tenant_id, payment_id = str(UUID(tenant_id)), str(UUID(payment_id))
    if not 1 <= limit <= 100 or not 0 <= offset <= 1_000_000:
        raise ValueError("refund pagination is outside the supported range")
    if connection.execute(
        "SELECT 1 FROM payments WHERE tenant_id = %s AND id = %s",
        (tenant_id, payment_id),
    ).fetchone() is None:
        raise LookupError("payment not found in the active tenant")
    total = connection.execute(
        "SELECT COUNT(*) FROM payment_refunds WHERE tenant_id = %s AND payment_id = %s",
        (tenant_id, payment_id),
    ).fetchone()[0]
    rows = connection.execute(
        """
        SELECT id, amount, currency, refund_channel, external_reference,
               reason, refunded_at, created_by, journal_entry_id, created_at, approval_request_id
          FROM payment_refunds
         WHERE tenant_id = %s AND payment_id = %s
         ORDER BY refunded_at DESC, id DESC
         LIMIT %s OFFSET %s
        """,
        (tenant_id, payment_id, limit, offset),
    ).fetchall()
    keys = (
        "id", "amount", "currency", "refund_channel", "external_reference",
        "reason", "refunded_at", "created_by", "journal_entry_id", "created_at",
        "approval_request_id",
    )
    return {"total": total, "items": [dict(zip(keys, row, strict=True)) for row in rows]}
