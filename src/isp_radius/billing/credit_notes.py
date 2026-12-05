"""Tenant-scoped credit notes against outstanding, tax-free issued invoices."""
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
        raise ValueError("credit note amount must be a finite positive Decimal")
    if value >= Decimal(1000000000000000):
        raise ValueError("credit note amount exceeds NUMERIC(19,4) capacity")
    try:
        result = value.quantize(_MONEY, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError("credit note amount exceeds NUMERIC(19,4) capacity") from exc
    if result <= 0:
        raise ValueError("credit note amount must remain positive at four-decimal precision")
    return result


def _digest(payload: dict[str, object]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _credit_note_accounts(
    connection: psycopg.Connection, *, tenant_id: str, invoice_id: str
) -> tuple[str, str, str]:
    rows = connection.execute(
        """
        SELECT receivable.id, receivable.account_type, receivable.is_active,
               revenue.id, revenue.account_type, revenue.is_active, invoice.currency
          FROM invoices invoice
          JOIN journal_entries source_journal
            ON source_journal.tenant_id = invoice.tenant_id
           AND source_journal.id = invoice.journal_entry_id
           AND source_journal.status = 'posted'
          JOIN journal_lines source_debit
            ON source_debit.tenant_id = invoice.tenant_id
           AND source_debit.journal_entry_id = invoice.journal_entry_id
           AND source_debit.side = 'debit'
           AND source_debit.amount = invoice.total
           AND source_debit.currency = invoice.currency
          JOIN chart_of_accounts receivable
            ON receivable.tenant_id = invoice.tenant_id
           AND receivable.id = source_debit.account_id
           AND receivable.currency = invoice.currency
          JOIN journal_lines source_credit
            ON source_credit.tenant_id = invoice.tenant_id
           AND source_credit.journal_entry_id = invoice.journal_entry_id
           AND source_credit.side = 'credit'
           AND source_credit.amount = invoice.total
           AND source_credit.currency = invoice.currency
          JOIN chart_of_accounts revenue
            ON revenue.tenant_id = invoice.tenant_id
           AND revenue.id = source_credit.account_id
           AND revenue.currency = invoice.currency
         WHERE invoice.tenant_id = %s AND invoice.id = %s
           AND invoice.status = 'issued' AND invoice.tax_total = 0
        """,
        (tenant_id, invoice_id),
    ).fetchall()
    if len(rows) != 1:
        raise ValueError("credit notes require one exact posted, tax-free invoice journal")
    row = rows[0]
    if row[1] != "asset" or not row[2]:
        raise ValueError("original invoice receivable account must be an active asset account")
    if row[4] != "revenue" or not row[5]:
        raise ValueError("original invoice revenue account must be an active revenue account")
    return str(row[0]), str(row[3]), str(row[6])


def _post_credit_note_journal(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    credit_note_id: str,
    invoice_id: str,
    amount: Decimal,
    currency: str,
    receivable_account_id: str,
    revenue_account_id: str,
    issued_at: datetime,
) -> str:
    journal_id = str(uuid4())
    reference = f"CN-{credit_note_id}"
    connection.execute(
        """
        INSERT INTO journal_entries (
            id, tenant_id, reference, description, effective_at, status
        ) VALUES (%s, %s, %s, %s, %s, 'draft')
        """,
        (
            journal_id, tenant_id, reference,
            f"Credit note {credit_note_id} for invoice {invoice_id}", issued_at,
        ),
    )
    for line_number, (account_id, side, memo) in enumerate(
        (
            (revenue_account_id, "debit", "Reverse original service revenue"),
            (receivable_account_id, "credit", "Reduce invoice receivable"),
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


def issue_credit_note(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    invoice_id: str,
    created_by: str,
    idempotency_key: str,
    amount: Decimal,
    reason: str,
) -> dict[str, object]:
    """Issue an immutable credit note against outstanding invoice value.

    If invoice value is already allocated, reverse the relevant allocation first.
    The caller owns the PostgreSQL transaction.
    """
    tenant_id, invoice_id, created_by = (
        str(UUID(tenant_id)), str(UUID(invoice_id)), str(UUID(created_by))
    )
    amount = _money(amount)
    if not isinstance(idempotency_key, str) or not 8 <= len(idempotency_key.strip()) <= 128:
        raise ValueError("idempotency_key must contain 8 to 128 nonblank characters")
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
        raise ValueError("credit note reason must contain 3 to 500 characters")
    idempotency_key = idempotency_key.strip()
    reason = reason.strip()
    digest = _digest({
        "tenant_id": tenant_id,
        "invoice_id": invoice_id,
        "created_by": created_by,
        "amount": str(amount),
        "reason": reason,
    })
    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"credit-note:{tenant_id}:{idempotency_key}",),
    )
    existing = connection.execute(
        """
        SELECT id, request_digest FROM credit_notes
         WHERE tenant_id = %s AND idempotency_key = %s
        """,
        (tenant_id, idempotency_key),
    ).fetchone()
    if existing is not None:
        if existing[1] != digest:
            raise ValueError("idempotency_key was already used for a different credit note")
        return get_credit_note(
            connection, tenant_id=tenant_id, credit_note_id=str(existing[0])
        )

    invoice = connection.execute(
        """
        SELECT total, currency, status, tax_total, issued_at
          FROM invoices
         WHERE tenant_id = %s AND id = %s
         FOR UPDATE
        """,
        (tenant_id, invoice_id),
    ).fetchone()
    if invoice is None:
        raise LookupError("invoice not found in the active tenant")
    if invoice[2] != "issued":
        raise ValueError("credit notes require an issued invoice")
    if invoice[3] != 0:
        raise ValueError("credit notes currently require a tax-free invoice")

    net_allocated = connection.execute(
        """
        SELECT
            COALESCE((
                SELECT SUM(a.amount) FROM payment_allocations a
                 WHERE a.tenant_id = %s AND a.invoice_id = %s
            ), 0) - COALESCE((
                SELECT SUM(r.amount)
                  FROM payment_allocation_reversals r
                  JOIN payment_allocations a
                    ON a.tenant_id = r.tenant_id AND a.id = r.allocation_id
                 WHERE a.tenant_id = %s AND a.invoice_id = %s
            ), 0)
        """,
        (tenant_id, invoice_id, tenant_id, invoice_id),
    ).fetchone()[0]
    credited = connection.execute(
        """
        SELECT COALESCE(SUM(amount), 0)
          FROM credit_notes
         WHERE tenant_id = %s AND invoice_id = %s
        """,
        (tenant_id, invoice_id),
    ).fetchone()[0]
    debited = connection.execute(
        """
        SELECT COALESCE(SUM(amount), 0)
          FROM debit_notes
         WHERE tenant_id = %s AND invoice_id = %s
        """,
        (tenant_id, invoice_id),
    ).fetchone()[0]
    if amount > invoice[0] + debited - net_allocated - credited:
        raise ValueError("credit note exceeds invoice outstanding amount")

    receivable_account_id, revenue_account_id, source_currency = _credit_note_accounts(
        connection, tenant_id=tenant_id, invoice_id=invoice_id
    )
    if source_currency != invoice[1]:
        raise ValueError("original invoice journal currency does not match invoice")

    issued_at = datetime.now(UTC)
    year = issued_at.year
    if year < 2000:
        raise ValueError("credit note issue year must be 2000 or later")
    next_value = connection.execute(
        """
        INSERT INTO credit_note_number_counters (tenant_id, numbering_year, next_value)
        VALUES (%s, %s, 2)
        ON CONFLICT (tenant_id, numbering_year)
        DO UPDATE SET next_value = credit_note_number_counters.next_value + 1
        RETURNING next_value - 1
        """,
        (tenant_id, year),
    ).fetchone()[0]
    credit_note_number = f"CN-{year}-{next_value:06d}"
    credit_note_id = str(uuid4())
    journal_id = _post_credit_note_journal(
        connection,
        tenant_id=tenant_id,
        credit_note_id=credit_note_id,
        invoice_id=invoice_id,
        amount=amount,
        currency=invoice[1],
        receivable_account_id=receivable_account_id,
        revenue_account_id=revenue_account_id,
        issued_at=issued_at,
    )
    connection.execute(
        """
        INSERT INTO credit_notes (
            id, tenant_id, invoice_id, credit_note_number, amount, currency,
            reason, idempotency_key, request_digest, created_by, issued_at,
            journal_entry_id
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            credit_note_id, tenant_id, invoice_id, credit_note_number, amount,
            invoice[1], reason, idempotency_key, digest, created_by, issued_at, journal_id,
        ),
    )
    return get_credit_note(
        connection, tenant_id=tenant_id, credit_note_id=credit_note_id
    )


def get_credit_note(
    connection: psycopg.Connection, *, tenant_id: str, credit_note_id: str
) -> dict[str, object]:
    row = connection.execute(
        """
        SELECT id, invoice_id, credit_note_number, amount, currency, reason,
               created_by, issued_at, journal_entry_id, created_at
          FROM credit_notes
         WHERE tenant_id = %s AND id = %s
        """,
        (str(UUID(tenant_id)), str(UUID(credit_note_id))),
    ).fetchone()
    if row is None:
        raise LookupError("credit note not found in the active tenant")
    keys = (
        "id", "invoice_id", "credit_note_number", "amount", "currency",
        "reason", "created_by", "issued_at", "journal_entry_id", "created_at",
    )
    return dict(zip(keys, row, strict=True))


def list_invoice_credit_notes(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    invoice_id: str,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, object]:
    tenant_id, invoice_id = str(UUID(tenant_id)), str(UUID(invoice_id))
    if not 1 <= limit <= 100 or not 0 <= offset <= 1_000_000:
        raise ValueError("credit note pagination is outside the supported range")
    if connection.execute(
        "SELECT 1 FROM invoices WHERE tenant_id = %s AND id = %s",
        (tenant_id, invoice_id),
    ).fetchone() is None:
        raise LookupError("invoice not found in the active tenant")
    total = connection.execute(
        "SELECT COUNT(*) FROM credit_notes WHERE tenant_id = %s AND invoice_id = %s",
        (tenant_id, invoice_id),
    ).fetchone()[0]
    rows = connection.execute(
        """
        SELECT id FROM credit_notes
         WHERE tenant_id = %s AND invoice_id = %s
         ORDER BY issued_at DESC, id DESC
         LIMIT %s OFFSET %s
        """,
        (tenant_id, invoice_id, limit, offset),
    ).fetchall()
    items = [
        get_credit_note(connection, tenant_id=tenant_id, credit_note_id=str(row[0]))
        for row in rows
    ]
    return {"items": items, "total": total, "limit": limit, "offset": offset}
