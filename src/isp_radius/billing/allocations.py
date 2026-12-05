"""Concurrency-safe payment allocation and compensating reversal services."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from uuid import UUID, uuid4

import psycopg

_MONEY = Decimal("0.0001")


def _money(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
        raise ValueError("allocation amount must be a finite positive Decimal")
    if value >= Decimal(1000000000000000):
        raise ValueError("allocation amount exceeds NUMERIC(19,4) capacity")
    try:
        result = value.quantize(_MONEY, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError("allocation amount exceeds NUMERIC(19,4) capacity") from exc
    if result <= 0:
        raise ValueError("allocation amount must remain positive at four-decimal precision")
    return result


def _digest(payload: dict[str, object]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _validate_request(
    *, tenant_id: str, created_by: str, idempotency_key: str, reason: str
) -> tuple[str, str]:
    tenant_id, created_by = str(UUID(tenant_id)), str(UUID(created_by))
    if not isinstance(idempotency_key, str) or not 8 <= len(idempotency_key) <= 128:
        raise ValueError("idempotency_key must contain 8 to 128 characters")
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
        raise ValueError("reason must contain 3 to 500 characters")
    return tenant_id, created_by


def _lock_payment_and_invoice(
    connection: psycopg.Connection, *, tenant_id: str, payment_id: str, invoice_id: str
) -> tuple[tuple[object, ...], tuple[object, ...]]:
    payment = connection.execute(
        """
        SELECT subscriber_id, amount, currency, channel
          FROM payments
         WHERE tenant_id = %s AND id = %s
         FOR UPDATE
        """,
        (tenant_id, payment_id),
    ).fetchone()
    invoice = connection.execute(
        """
        SELECT subscriber_id, status, total, currency
          FROM invoices
         WHERE tenant_id = %s AND id = %s
         FOR UPDATE
        """,
        (tenant_id, invoice_id),
    ).fetchone()
    if payment is None:
        raise LookupError("payment not found in the active tenant")
    if invoice is None:
        raise LookupError("invoice not found in the active tenant")
    if payment[0] != invoice[0]:
        raise ValueError("payment and invoice must belong to the same subscriber")
    if invoice[1] != "issued":
        raise ValueError("only issued invoices can receive payment allocations")
    if payment[2] != invoice[3]:
        raise ValueError("payment and invoice currency must match")
    return payment, invoice


def _net_allocated(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    column: str,
    record_id: str,
) -> Decimal:
    if column not in {"payment_id", "invoice_id"}:
        raise ValueError("unsupported allocation balance key")
    row = connection.execute(
        f"""
        SELECT
            COALESCE((
                SELECT SUM(amount) FROM payment_allocations
                 WHERE tenant_id = %s AND {column} = %s
            ), 0)
            -
            COALESCE((
                SELECT SUM(r.amount)
                  FROM payment_allocation_reversals r
                  JOIN payment_allocations pa
                    ON pa.tenant_id = r.tenant_id AND pa.id = r.allocation_id
                 WHERE pa.tenant_id = %s AND pa.{column} = %s
            ), 0)
        """,
        (tenant_id, record_id, tenant_id, record_id),
    ).fetchone()
    return row[0]


def _net_refunded(
    connection: psycopg.Connection, *, tenant_id: str, payment_id: str
) -> Decimal:
    row = connection.execute(
        """
        SELECT COALESCE(SUM(amount), 0)
          FROM payment_refunds
         WHERE tenant_id = %s AND payment_id = %s
        """,
        (tenant_id, payment_id),
    ).fetchone()
    return row[0]


def _net_debited(
    connection: psycopg.Connection, *, tenant_id: str, invoice_id: str
) -> Decimal:
    row = connection.execute(
        """
        SELECT COALESCE(SUM(amount), 0)
          FROM debit_notes
         WHERE tenant_id = %s AND invoice_id = %s
        """,
        (tenant_id, invoice_id),
    ).fetchone()
    return row[0]


def _net_credited(
    connection: psycopg.Connection, *, tenant_id: str, invoice_id: str
) -> Decimal:
    row = connection.execute(
        """
        SELECT COALESCE(SUM(amount), 0)
          FROM credit_notes
         WHERE tenant_id = %s AND invoice_id = %s
        """,
        (tenant_id, invoice_id),
    ).fetchone()
    return row[0]


def _posting_accounts(
    connection: psycopg.Connection, *, tenant_id: str, payment_id: str, invoice_id: str
) -> tuple[str, str]:
    row = connection.execute(
        """
        SELECT payment_credit.id, payment_credit.account_type, payment_credit.is_active,
               invoice_receivable.id, invoice_receivable.account_type,
               invoice_receivable.is_active
          FROM payments payment
          JOIN journal_entries payment_journal
            ON payment_journal.tenant_id = payment.tenant_id
           AND payment_journal.id = payment.journal_entry_id
           AND payment_journal.status = 'posted'
          JOIN journal_lines source_credit
            ON source_credit.tenant_id = payment.tenant_id
           AND source_credit.journal_entry_id = payment.journal_entry_id
           AND source_credit.side = 'credit'
           AND source_credit.amount = payment.amount
           AND source_credit.currency = payment.currency
          JOIN chart_of_accounts payment_credit
            ON payment_credit.tenant_id = payment.tenant_id
           AND payment_credit.id = source_credit.account_id
           AND payment_credit.currency = payment.currency
          JOIN invoices invoice
            ON invoice.tenant_id = payment.tenant_id
           AND invoice.id = %s
          JOIN journal_entries invoice_journal
            ON invoice_journal.tenant_id = invoice.tenant_id
           AND invoice_journal.id = invoice.journal_entry_id
           AND invoice_journal.status = 'posted'
          JOIN journal_lines source_receivable
            ON source_receivable.tenant_id = invoice.tenant_id
           AND source_receivable.journal_entry_id = invoice.journal_entry_id
           AND source_receivable.side = 'debit'
           AND source_receivable.amount = invoice.total
           AND source_receivable.currency = invoice.currency
          JOIN chart_of_accounts invoice_receivable
            ON invoice_receivable.tenant_id = invoice.tenant_id
           AND invoice_receivable.id = source_receivable.account_id
           AND invoice_receivable.currency = invoice.currency
         WHERE payment.tenant_id = %s AND payment.id = %s
        """,
        (invoice_id, tenant_id, payment_id),
    ).fetchone()
    if row is None:
        raise ValueError("payment and invoice must have posted source journals")
    if row[1] != "liability" or not row[2]:
        raise ValueError("original payment customer-credit account must be an active liability")
    if row[4] != "asset" or not row[5]:
        raise ValueError("original invoice receivable account must be an active asset")
    return str(row[0]), str(row[3])

def _post_allocation_journal(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    reference: str,
    description: str,
    effective_at: datetime,
    amount: Decimal,
    currency: str,
    debit_account_id: str,
    credit_account_id: str,
    memo: str,
) -> str:
    journal_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO journal_entries (
            id, tenant_id, reference, description, effective_at, status
        ) VALUES (%s, %s, %s, %s, %s, 'draft')
        """,
        (journal_id, tenant_id, reference, description, effective_at, ),
    )
    for line_number, (account_id, side) in enumerate(
        ((debit_account_id, "debit"), (credit_account_id, "credit")), start=1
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


def create_payment_allocation(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    payment_id: str,
    invoice_id: str,
    created_by: str,
    idempotency_key: str,
    amount: Decimal,
    reason: str,
) -> dict[str, object]:
    """Allocate confirmed customer credit to an issued invoice under row locks."""
    tenant_id, created_by = _validate_request(
        tenant_id=tenant_id, created_by=created_by,
        idempotency_key=idempotency_key, reason=reason,
    )
    payment_id, invoice_id = str(UUID(payment_id)), str(UUID(invoice_id))
    amount = _money(amount)
    reason = reason.strip()
    digest = _digest({
        "tenant_id": tenant_id, "payment_id": payment_id, "invoice_id": invoice_id,
        "created_by": created_by, "amount": str(amount), "reason": reason,
    })
    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"payment-allocation:{tenant_id}:{idempotency_key}",),
    )
    existing = connection.execute(
        """
        SELECT id, request_digest FROM payment_allocations
         WHERE tenant_id = %s AND idempotency_key = %s
        """,
        (tenant_id, idempotency_key),
    ).fetchone()
    if existing is not None:
        if existing[1] != digest:
            raise ValueError("idempotency_key was already used for a different allocation")
        return get_payment_allocation(
            connection, tenant_id=tenant_id, allocation_id=str(existing[0])
        )

    payment, invoice = _lock_payment_and_invoice(
        connection, tenant_id=tenant_id, payment_id=payment_id, invoice_id=invoice_id
    )
    net_allocated = _net_allocated(
        connection, tenant_id=tenant_id, column="payment_id", record_id=payment_id
    )
    refunded = _net_refunded(connection, tenant_id=tenant_id, payment_id=payment_id)
    if amount > payment[1] - net_allocated - refunded:
        raise ValueError("allocation exceeds available payment credit after refunds")
    invoice_allocated = _net_allocated(
        connection, tenant_id=tenant_id, column="invoice_id", record_id=invoice_id
    )
    invoice_credited = _net_credited(
        connection, tenant_id=tenant_id, invoice_id=invoice_id
    )
    invoice_debited = _net_debited(
        connection, tenant_id=tenant_id, invoice_id=invoice_id
    )
    if amount > invoice[2] + invoice_debited - invoice_allocated - invoice_credited:
        raise ValueError("allocation exceeds invoice outstanding amount after adjustments")

    credit_account, receivable_account = _posting_accounts(
        connection, tenant_id=tenant_id, payment_id=payment_id, invoice_id=invoice_id
    )
    allocation_id = str(uuid4())
    now = datetime.now(UTC)
    journal_id = _post_allocation_journal(
        connection,
        tenant_id=tenant_id,
        reference=f"ALLOC-{allocation_id}",
        description=f"Payment allocation {allocation_id}",
        effective_at=now,
        amount=amount,
        currency=payment[2],
        debit_account_id=credit_account,
        credit_account_id=receivable_account,
        memo="Payment credit allocated to invoice",
    )
    connection.execute(
        """
        INSERT INTO payment_allocations (
            id, tenant_id, payment_id, invoice_id, amount, currency, reason,
            idempotency_key, request_digest, created_by, journal_entry_id
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            allocation_id, tenant_id, payment_id, invoice_id, amount, payment[2],
            reason, idempotency_key, digest, created_by, journal_id,
        ),
    )
    return get_payment_allocation(
        connection, tenant_id=tenant_id, allocation_id=allocation_id
    )


def reverse_payment_allocation(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    allocation_id: str,
    created_by: str,
    idempotency_key: str,
    amount: Decimal,
    reason: str,
) -> dict[str, object]:
    """Create a compensating journal for a full or partial allocation reversal."""
    tenant_id, created_by = _validate_request(
        tenant_id=tenant_id, created_by=created_by,
        idempotency_key=idempotency_key, reason=reason,
    )
    allocation_id = str(UUID(allocation_id))
    amount = _money(amount)
    reason = reason.strip()
    digest = _digest({
        "tenant_id": tenant_id, "allocation_id": allocation_id,
        "created_by": created_by, "amount": str(amount), "reason": reason,
    })
    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"payment-allocation-reversal:{tenant_id}:{idempotency_key}",),
    )
    existing = connection.execute(
        """
        SELECT id, request_digest FROM payment_allocation_reversals
         WHERE tenant_id = %s AND idempotency_key = %s
        """,
        (tenant_id, idempotency_key),
    ).fetchone()
    if existing is not None:
        if existing[1] != digest:
            raise ValueError("idempotency_key was already used for a different allocation reversal")
        return get_payment_allocation_reversal(
            connection, tenant_id=tenant_id, reversal_id=str(existing[0])
        )

    allocation = connection.execute(
        """
        SELECT payment_id, invoice_id
          FROM payment_allocations
         WHERE tenant_id = %s AND id = %s
        """,
        (tenant_id, allocation_id),
    ).fetchone()
    if allocation is None:
        raise LookupError("payment allocation not found in the active tenant")
    payment_id, invoice_id = str(allocation[0]), str(allocation[1])
    payment, invoice = _lock_payment_and_invoice(
        connection, tenant_id=tenant_id, payment_id=payment_id, invoice_id=invoice_id
    )
    locked_allocation = connection.execute(
        """
        SELECT amount, currency FROM payment_allocations
         WHERE tenant_id = %s AND id = %s
         FOR UPDATE
        """,
        (tenant_id, allocation_id),
    ).fetchone()
    if locked_allocation is None:
        raise LookupError("payment allocation not found in the active tenant")
    reversed_total = connection.execute(
        """
        SELECT COALESCE(SUM(amount), 0)
          FROM payment_allocation_reversals
         WHERE tenant_id = %s AND allocation_id = %s
        """,
        (tenant_id, allocation_id),
    ).fetchone()[0]
    remaining = locked_allocation[0] - reversed_total
    if locked_allocation[1] != payment[2] or locked_allocation[1] != invoice[3]:
        raise ValueError("allocation reversal currency mismatch")
    if amount > remaining:
        raise ValueError("allocation reversal exceeds remaining allocated amount")

    credit_account, receivable_account = _posting_accounts(
        connection, tenant_id=tenant_id, payment_id=payment_id, invoice_id=invoice_id
    )
    reversal_id = str(uuid4())
    now = datetime.now(UTC)
    journal_id = _post_allocation_journal(
        connection,
        tenant_id=tenant_id,
        reference=f"ALLOCREV-{reversal_id}",
        description=f"Payment allocation reversal {reversal_id}",
        effective_at=now,
        amount=amount,
        currency=payment[2],
        debit_account_id=receivable_account,
        credit_account_id=credit_account,
        memo="Compensating payment allocation reversal",
    )
    connection.execute(
        """
        INSERT INTO payment_allocation_reversals (
            id, tenant_id, allocation_id, amount, currency, reason,
            idempotency_key, request_digest, created_by, journal_entry_id
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            reversal_id, tenant_id, allocation_id, amount, payment[2], reason,
            idempotency_key, digest, created_by, journal_id,
        ),
    )
    return get_payment_allocation_reversal(
        connection, tenant_id=tenant_id, reversal_id=reversal_id
    )


def get_payment_allocation(
    connection: psycopg.Connection, *, tenant_id: str, allocation_id: str
) -> dict[str, object]:
    tenant_id, allocation_id = str(UUID(tenant_id)), str(UUID(allocation_id))
    row = connection.execute(
        """
        SELECT id, payment_id, invoice_id, amount, currency, reason,
               created_by, created_at, journal_entry_id
          FROM payment_allocations
         WHERE tenant_id = %s AND id = %s
        """,
        (tenant_id, allocation_id),
    ).fetchone()
    if row is None:
        raise LookupError("payment allocation not found in the active tenant")
    keys = (
        "id", "payment_id", "invoice_id", "amount", "currency", "reason",
        "created_by", "created_at", "journal_entry_id",
    )
    reversal_rows = connection.execute(
        """
        SELECT id, amount, reason, created_by, created_at, journal_entry_id
          FROM payment_allocation_reversals
         WHERE tenant_id = %s AND allocation_id = %s
         ORDER BY created_at, id
        """,
        (tenant_id, allocation_id),
    ).fetchall()
    reversal_keys = ("id", "amount", "reason", "created_by", "created_at", "journal_entry_id")
    result = dict(zip(keys, row))
    reversed_amount = sum((item[1] for item in reversal_rows), Decimal("0.0000"))
    result["reversals"] = [dict(zip(reversal_keys, item)) for item in reversal_rows]
    result["reversed_amount"] = reversed_amount
    result["remaining_amount"] = row[3] - reversed_amount
    return result


def get_payment_allocation_reversal(
    connection: psycopg.Connection, *, tenant_id: str, reversal_id: str
) -> dict[str, object]:
    tenant_id, reversal_id = str(UUID(tenant_id)), str(UUID(reversal_id))
    row = connection.execute(
        """
        SELECT id, allocation_id, amount, currency, reason,
               created_by, created_at, journal_entry_id
          FROM payment_allocation_reversals
         WHERE tenant_id = %s AND id = %s
        """,
        (tenant_id, reversal_id),
    ).fetchone()
    if row is None:
        raise LookupError("payment allocation reversal not found in the active tenant")
    keys = (
        "id", "allocation_id", "amount", "currency", "reason",
        "created_by", "created_at", "journal_entry_id",
    )
    return dict(zip(keys, row))


def get_payment_credit_balance(
    connection: psycopg.Connection, *, tenant_id: str, payment_id: str
) -> dict[str, object]:
    tenant_id, payment_id = str(UUID(tenant_id)), str(UUID(payment_id))
    row = connection.execute(
        """
        SELECT amount, currency FROM payments
         WHERE tenant_id = %s AND id = %s
        """,
        (tenant_id, payment_id),
    ).fetchone()
    if row is None:
        raise LookupError("payment not found in the active tenant")
    allocated = _net_allocated(
        connection, tenant_id=tenant_id, column="payment_id", record_id=payment_id
    )
    refunded = _net_refunded(connection, tenant_id=tenant_id, payment_id=payment_id)
    return {
        "payment_id": payment_id, "currency": row[1], "payment_amount": row[0],
        "allocated_amount": allocated, "refunded_amount": refunded,
        "available_credit": row[0] - allocated - refunded,
    }


def get_invoice_outstanding_balance(
    connection: psycopg.Connection, *, tenant_id: str, invoice_id: str
) -> dict[str, object]:
    tenant_id, invoice_id = str(UUID(tenant_id)), str(UUID(invoice_id))
    row = connection.execute(
        """
        SELECT total, currency, status FROM invoices
         WHERE tenant_id = %s AND id = %s
        """,
        (tenant_id, invoice_id),
    ).fetchone()
    if row is None:
        raise LookupError("invoice not found in the active tenant")
    if row[2] != "issued":
        raise ValueError("only issued invoices have an outstanding balance")
    allocated = _net_allocated(
        connection, tenant_id=tenant_id, column="invoice_id", record_id=invoice_id
    )
    credited = _net_credited(connection, tenant_id=tenant_id, invoice_id=invoice_id)
    debited = _net_debited(connection, tenant_id=tenant_id, invoice_id=invoice_id)
    return {
        "invoice_id": invoice_id, "currency": row[1], "status": row[2],
        "invoice_total": row[0], "allocated_amount": allocated,
        "credited_amount": credited, "debited_amount": debited,
        "outstanding_amount": row[0] + debited - allocated - credited,
    }


def list_payment_allocations(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    payment_id: str,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, object]:
    tenant_id, payment_id = str(UUID(tenant_id)), str(UUID(payment_id))
    if not 1 <= limit <= 100 or not 0 <= offset <= 1_000_000:
        raise ValueError("allocation pagination is outside the allowed bounds")
    if connection.execute(
        "SELECT 1 FROM payments WHERE tenant_id = %s AND id = %s",
        (tenant_id, payment_id),
    ).fetchone() is None:
        raise LookupError("payment not found in the active tenant")
    total = connection.execute(
        "SELECT COUNT(*) FROM payment_allocations WHERE tenant_id = %s AND payment_id = %s",
        (tenant_id, payment_id),
    ).fetchone()[0]
    rows = connection.execute(
        """
        SELECT id FROM payment_allocations
         WHERE tenant_id = %s AND payment_id = %s
         ORDER BY created_at DESC, id DESC
         LIMIT %s OFFSET %s
        """,
        (tenant_id, payment_id, limit, offset),
    ).fetchall()
    items = [
        get_payment_allocation(connection, tenant_id=tenant_id, allocation_id=str(row[0]))
        for row in rows
    ]
    return {"items": items, "total": total, "limit": limit, "offset": offset}
