"""Tenant-scoped payment allocation and derived customer-credit balances.

Allocation is immutable and posts liability-to-receivable settlement atomically.
The caller owns the PostgreSQL transaction and supplies authenticated identities.
"""
from __future__ import annotations

import hashlib
import json
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from uuid import UUID, uuid4

import psycopg

_MONEY = Decimal("0.0001")


def _amount(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
        raise ValueError("allocation amount must be a finite positive Decimal")
    if value >= Decimal(1000000000000000):
        raise ValueError("allocation amount exceeds NUMERIC(19,4) capacity")
    try:
        normalized = value.quantize(_MONEY, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError("allocation amount exceeds NUMERIC(19,4) capacity") from exc
    if normalized <= 0:
        raise ValueError("allocation amount must remain positive at four-decimal precision")
    return normalized


def allocate_payment(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    payment_id: str,
    invoice_id: str,
    created_by: str,
    idempotency_key: str,
    amount: Decimal,
) -> dict[str, object]:
    """Apply part or all of one confirmed payment to one issued invoice."""
    tenant_id, payment_id, invoice_id, created_by = (
        str(UUID(tenant_id)), str(UUID(payment_id)),
        str(UUID(invoice_id)), str(UUID(created_by)),
    )
    amount = _amount(amount)
    if not isinstance(idempotency_key, str) or not 8 <= len(idempotency_key) <= 128:
        raise ValueError("idempotency_key must contain 8 to 128 characters")
    payload = {
        "tenant_id": tenant_id, "payment_id": payment_id, "invoice_id": invoice_id,
        "created_by": created_by, "amount": str(amount),
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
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
        return get_allocation(
            connection, tenant_id=tenant_id, allocation_id=str(existing[0])
        )

    payment = connection.execute(
        """
        SELECT subscriber_id, amount, currency, channel, source_kind
          FROM payments
         WHERE tenant_id = %s AND id = %s
         FOR UPDATE
        """,
        (tenant_id, payment_id),
    ).fetchone()
    if payment is None:
        raise LookupError("payment not found in the active tenant")
    subscriber_id, payment_amount, currency, channel, _source_kind = payment
    invoice = connection.execute(
        """
        SELECT subscriber_id, total, currency, status, invoice_number
          FROM invoices
         WHERE tenant_id = %s AND id = %s
         FOR UPDATE
        """,
        (tenant_id, invoice_id),
    ).fetchone()
    if invoice is None:
        raise LookupError("invoice not found in the active tenant")
    if str(invoice[0]) != str(subscriber_id):
        raise ValueError("payment and invoice must belong to the same subscriber")
    if invoice[2] != currency:
        raise ValueError("payment and invoice currencies must match")
    if invoice[3] != "issued":
        raise ValueError("only issued invoices can receive payment allocations")

    already_payment = connection.execute(
        """
        SELECT COALESCE(SUM(amount), 0) FROM payment_allocations
         WHERE tenant_id = %s AND payment_id = %s
        """,
        (tenant_id, payment_id),
    ).fetchone()[0]
    already_invoice = connection.execute(
        """
        SELECT COALESCE(SUM(amount), 0) FROM payment_allocations
         WHERE tenant_id = %s AND invoice_id = %s
        """,
        (tenant_id, invoice_id),
    ).fetchone()[0]
    payment_available = payment_amount - already_payment
    invoice_due = invoice[1] - already_invoice
    if amount > payment_available:
        raise ValueError("allocation exceeds the payment's available amount")
    if amount > invoice_due:
        raise ValueError("allocation exceeds the invoice's outstanding amount")

    profile = connection.execute(
        """
        SELECT credit.id, credit.account_type, credit.is_active,
               receivable.id, receivable.account_type, receivable.is_active
          FROM payment_posting_profiles payment_profile
          JOIN chart_of_accounts credit
            ON credit.tenant_id = payment_profile.tenant_id
           AND credit.id = payment_profile.customer_credit_account_id
           AND credit.currency = payment_profile.currency
          JOIN invoice_posting_profiles invoice_profile
            ON invoice_profile.tenant_id = payment_profile.tenant_id
           AND invoice_profile.currency = payment_profile.currency
          JOIN chart_of_accounts receivable
            ON receivable.tenant_id = invoice_profile.tenant_id
           AND receivable.id = invoice_profile.receivable_account_id
           AND receivable.currency = invoice_profile.currency
         WHERE payment_profile.tenant_id = %s
           AND payment_profile.currency = %s
           AND payment_profile.channel = %s
        """,
        (tenant_id, currency, channel),
    ).fetchone()
    if profile is None:
        raise ValueError("configure payment and invoice posting profiles before allocation")
    if profile[1] != "liability" or not profile[2]:
        raise ValueError("customer-credit account must be an active liability account")
    if profile[4] != "asset" or not profile[5]:
        raise ValueError("invoice receivable account must be an active asset account")
    if profile[0] == profile[3]:
        raise ValueError("customer-credit and receivable accounts must be different")

    allocation_id = str(uuid4())
    journal_id = str(uuid4())
    reference = f"ALC-{allocation_id.replace('-', '')[:16].upper()}"
    connection.execute(
        """
        INSERT INTO journal_entries (
            id, tenant_id, reference, description, effective_at, status
        ) VALUES (%s, %s, %s, %s, now(), 'draft')
        """,
        (
            journal_id, tenant_id, reference,
            f"Payment allocation {reference} to invoice {invoice[4]}",
        ),
    )
    for line_number, (account_id, side) in enumerate(
        ((profile[0], "debit"), (profile[3], "credit")), start=1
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
                line_number, side, amount, currency, "Payment allocation",
            ),
        )
    connection.execute(
        "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
        (tenant_id, journal_id),
    )
    connection.execute(
        """
        INSERT INTO payment_allocations (
            id, tenant_id, payment_id, invoice_id, subscriber_id,
            amount, currency, idempotency_key, request_digest,
            created_by, journal_entry_id
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            allocation_id, tenant_id, payment_id, invoice_id, subscriber_id,
            amount, currency, idempotency_key, digest, created_by, journal_id,
        ),
    )
    return get_allocation(
        connection, tenant_id=tenant_id, allocation_id=allocation_id
    )


def get_allocation(
    connection: psycopg.Connection, *, tenant_id: str, allocation_id: str
) -> dict[str, object]:
    tenant_id, allocation_id = str(UUID(tenant_id)), str(UUID(allocation_id))
    row = connection.execute(
        """
        SELECT id, payment_id, invoice_id, subscriber_id, amount, currency,
               idempotency_key, created_by, journal_entry_id, created_at
          FROM payment_allocations
         WHERE tenant_id = %s AND id = %s
        """,
        (tenant_id, allocation_id),
    ).fetchone()
    if row is None:
        raise LookupError("payment allocation not found in the active tenant")
    keys = (
        "id", "payment_id", "invoice_id", "subscriber_id", "amount", "currency",
        "idempotency_key", "created_by", "journal_entry_id", "created_at",
    )
    return dict(zip(keys, row))


def get_invoice_balance(
    connection: psycopg.Connection, *, tenant_id: str, invoice_id: str
) -> dict[str, object]:
    tenant_id, invoice_id = str(UUID(tenant_id)), str(UUID(invoice_id))
    row = connection.execute(
        """
        SELECT i.id, i.invoice_number, i.subscriber_id, i.status, i.currency, i.total,
               COALESCE(SUM(a.amount), 0)
          FROM invoices i
          LEFT JOIN payment_allocations a
            ON a.tenant_id = i.tenant_id AND a.invoice_id = i.id
         WHERE i.tenant_id = %s AND i.id = %s
         GROUP BY i.tenant_id, i.id
        """,
        (tenant_id, invoice_id),
    ).fetchone()
    if row is None:
        raise LookupError("invoice not found in the active tenant")
    allocated = row[6]
    return {
        "invoice_id": row[0], "invoice_number": row[1],
        "subscriber_id": row[2], "status": row[3], "currency": row[4],
        "total": row[5], "allocated": allocated,
        "outstanding": row[5] - allocated,
    }


def list_customer_credit(
    connection: psycopg.Connection, *, tenant_id: str, subscriber_id: str
) -> dict[str, object]:
    tenant_id, subscriber_id = str(UUID(tenant_id)), str(UUID(subscriber_id))
    subscriber = connection.execute(
        "SELECT id FROM subscribers WHERE tenant_id = %s AND id = %s",
        (tenant_id, subscriber_id),
    ).fetchone()
    if subscriber is None:
        raise LookupError("subscriber not found in the active tenant")
    rows = connection.execute(
        """
        WITH received AS (
            SELECT currency, SUM(amount) AS amount
              FROM payments
             WHERE tenant_id = %s AND subscriber_id = %s
             GROUP BY currency
        ), allocated AS (
            SELECT currency, SUM(amount) AS amount
              FROM payment_allocations
             WHERE tenant_id = %s AND subscriber_id = %s
             GROUP BY currency
        )
        SELECT received.currency, received.amount,
               COALESCE(allocated.amount, 0)
          FROM received
          LEFT JOIN allocated USING (currency)
         ORDER BY received.currency
        """,
        (tenant_id, subscriber_id, tenant_id, subscriber_id),
    ).fetchall()
    return {
        "subscriber_id": subscriber_id,
        "balances": [
            {
                "currency": row[0],
                "received": row[1],
                "allocated": row[2],
                "available_credit": row[1] - row[2],
            }
            for row in rows
        ],
    }
