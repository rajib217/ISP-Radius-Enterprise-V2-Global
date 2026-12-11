"""Tenant-scoped invoice draft and issue operations.

All monetary arithmetic uses Decimal and NUMERIC(19,4). The caller owns the
database transaction and supplies tenant/operator identities from its session.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from uuid import uuid4

import psycopg

_MONEY = Decimal("0.0001")
_ZERO = Decimal("0.0000")


def _money(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError("money values must be finite Decimal instances")
    if abs(value) >= Decimal(1000000000000000):
        raise ValueError("money value exceeds NUMERIC(19,4) capacity")
    try:
        return value.quantize(_MONEY, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError("money value exceeds NUMERIC(19,4) capacity") from exc


def _quantity(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
        raise ValueError("quantity must be a finite positive Decimal")
    if value >= Decimal(1000000000000000):
        raise ValueError("quantity exceeds NUMERIC(19,4) capacity")
    try:
        normalized = value.quantize(_MONEY, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError("quantity exceeds NUMERIC(19,4) capacity") from exc
    if normalized <= 0:
        raise ValueError("quantity must remain positive at four-decimal precision")
    return normalized


def _rate(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0 or value > 1:
        raise ValueError("tax_rate must be between zero and one")
    return value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True, slots=True)
class InvoiceLineInput:
    description: str
    quantity: Decimal
    unit_price: Decimal
    discount_amount: Decimal = _ZERO
    tax_rate: Decimal = _ZERO
    service_plan_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.description, str) or not self.description.strip():
            raise ValueError("invoice line description is required")
        if len(self.description.strip()) > 500:
            raise ValueError("invoice line description is too long")
        _quantity(self.quantity)
        if not isinstance(self.unit_price, Decimal) or not self.unit_price.is_finite():
            raise ValueError("unit_price must be a finite Decimal")
        if self.unit_price < 0:
            raise ValueError("unit_price cannot be negative")
        if not isinstance(self.discount_amount, Decimal) or not self.discount_amount.is_finite():
            raise ValueError("discount_amount must be a finite Decimal")
        if self.discount_amount < 0:
            raise ValueError("discount_amount cannot be negative")
        if not isinstance(self.tax_rate, Decimal) or not self.tax_rate.is_finite():
            raise ValueError("tax_rate must be a finite Decimal")
        if self.tax_rate < 0 or self.tax_rate > 1:
            raise ValueError("tax_rate must be between zero and one")
        if self.service_plan_id is not None:
            from uuid import UUID

            try:
                UUID(self.service_plan_id)
            except (ValueError, TypeError, AttributeError) as exc:
                raise ValueError("service_plan_id must be a valid UUID") from exc

    def amounts(self) -> tuple[Decimal, Decimal, Decimal, Decimal]:
        quantity = _quantity(self.quantity)
        gross = _money(quantity * _money(self.unit_price))
        discount = _money(self.discount_amount)
        if discount > gross:
            raise ValueError("discount cannot exceed the line gross amount")
        taxable = gross - discount
        tax = _money(taxable * _rate(self.tax_rate))
        return gross, discount, tax, _money(taxable + tax)


def _request_digest(
    *, subscriber_id: str, created_by: str, due_date: date, service_period_start: date | None,
    service_period_end: date | None, lines: tuple[InvoiceLineInput, ...],
) -> str:
    payload = {
        "subscriber_id": subscriber_id,
        "created_by": created_by,
        "due_date": due_date.isoformat(),
        "service_period_start": service_period_start.isoformat() if service_period_start else None,
        "service_period_end": service_period_end.isoformat() if service_period_end else None,
        "lines": [
            {
                "description": line.description.strip(),
                "quantity": str(_quantity(line.quantity)),
                "unit_price": (
                    None if line.service_plan_id is not None else str(_money(line.unit_price))
                ),
                "discount_amount": str(_money(line.discount_amount)),
                "tax_rate": str(_rate(line.tax_rate)),
                "service_plan_id": line.service_plan_id,
            }
            for line in lines
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def create_invoice_draft(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    subscriber_id: str,
    created_by: str,
    idempotency_key: str,
    due_date: date,
    lines: tuple[InvoiceLineInput, ...],
    service_period_start: date | None = None,
    service_period_end: date | None = None,
) -> dict[str, object]:
    """Create an idempotent draft, taking customer and plan details from PostgreSQL."""
    from uuid import UUID

    tenant_id, subscriber_id, created_by = (
        str(UUID(tenant_id)), str(UUID(subscriber_id)), str(UUID(created_by))
    )
    if not isinstance(idempotency_key, str) or not 8 <= len(idempotency_key) <= 128:
        raise ValueError("idempotency_key must contain 8 to 128 characters")
    if not lines or len(lines) > 100:
        raise ValueError("an invoice must contain between 1 and 100 lines")
    if service_period_end is not None and service_period_start is None:
        raise ValueError("service_period_start is required when an end date is supplied")
    if service_period_start and service_period_end and service_period_end < service_period_start:
        raise ValueError("service_period_end cannot precede service_period_start")

    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"invoice-idempotency:{tenant_id}:{idempotency_key}",),
    )
    digest = _request_digest(
        subscriber_id=subscriber_id, created_by=created_by, due_date=due_date,
        service_period_start=service_period_start,
        service_period_end=service_period_end, lines=lines,
    )
    subscriber = connection.execute(
        """
        SELECT s.full_name, s.username, p.currency
          FROM subscribers s
          JOIN service_plans p
            ON p.tenant_id = s.tenant_id AND p.id = s.service_plan_id
         WHERE s.tenant_id = %s AND s.id = %s
        """,
        (tenant_id, subscriber_id),
    ).fetchone()
    if subscriber is None:
        raise LookupError("subscriber not found in the active tenant")
    customer_name, username, default_currency = subscriber

    existing = connection.execute(
        """
        SELECT id, request_digest FROM invoices
         WHERE tenant_id = %s AND idempotency_key = %s
        """,
        (tenant_id, idempotency_key),
    ).fetchone()
    if existing is not None:
        if existing[1] != digest:
            raise ValueError("idempotency_key was already used for a different invoice request")
        return get_invoice(connection, tenant_id=tenant_id, invoice_id=str(existing[0]))

    invoice_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO invoices (
            id, tenant_id, subscriber_id, currency, customer_name_snapshot,
            customer_username_snapshot, due_date, service_period_start,
            service_period_end, idempotency_key, request_digest, created_by
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            invoice_id, tenant_id, subscriber_id, default_currency,
            customer_name, username, due_date, service_period_start,
            service_period_end, idempotency_key, digest, created_by,
        ),
    )

    totals = [_ZERO, _ZERO, _ZERO, _ZERO]
    for index, line in enumerate(lines, start=1):
        description = line.description.strip()
        plan_code = plan_name = None
        unit_price = _money(line.unit_price)
        currency = default_currency
        plan_id = line.service_plan_id
        if plan_id is not None:
            plan = connection.execute(
                """
                SELECT code, name, price, currency, enabled
                  FROM service_plans
                 WHERE tenant_id = %s AND id = %s
                """,
                (tenant_id, plan_id),
            ).fetchone()
            if plan is None or not plan[4]:
                raise ValueError("service plan is unavailable in the active tenant")
            plan_code, plan_name, plan_price, currency, _enabled = plan
            unit_price = _money(plan_price)
            description = line.description.strip() or str(plan_name)
        if currency != default_currency:
            raise ValueError("all invoice lines must use the subscriber plan currency")
        normalized = InvoiceLineInput(
            description=description,
            quantity=line.quantity,
            unit_price=unit_price,
            discount_amount=line.discount_amount,
            tax_rate=_rate(line.tax_rate),
            service_plan_id=plan_id,
        )
        gross, discount, tax, total = normalized.amounts()
        totals = [a + b for a, b in zip(totals, (gross, discount, tax, total))]
        connection.execute(
            """
            INSERT INTO invoice_lines (
                id, tenant_id, invoice_id, line_number, service_plan_id,
                description_snapshot, plan_code_snapshot, plan_name_snapshot,
                quantity, unit_price, discount_amount, tax_rate, tax_amount,
                line_total, currency
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                str(uuid4()), tenant_id, invoice_id, index, plan_id,
                description, plan_code, plan_name, _quantity(line.quantity),
                unit_price, _money(line.discount_amount), _rate(line.tax_rate), tax,
                total, currency,
            ),
        )
    connection.execute(
        """
        UPDATE invoices
           SET subtotal = %s, discount_total = %s, tax_total = %s, total = %s
         WHERE tenant_id = %s AND id = %s AND status = 'draft'
        """,
        (*(_money(value) for value in totals), tenant_id, invoice_id),
    )
    return get_invoice(connection, tenant_id=tenant_id, invoice_id=invoice_id)


def issue_invoice(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    invoice_id: str,
    issue_date: date,
) -> dict[str, object]:
    """Refresh issue-time snapshots, post the invoice and freeze it atomically."""
    from uuid import UUID

    tenant_id, invoice_id = str(UUID(tenant_id)), str(UUID(invoice_id))
    invoice = connection.execute(
        """
        SELECT status, due_date, subscriber_id, currency
          FROM invoices
         WHERE tenant_id = %s AND id = %s
         FOR UPDATE
        """,
        (tenant_id, invoice_id),
    ).fetchone()
    if invoice is None:
        raise LookupError("invoice not found in the active tenant")
    if invoice[0] != "draft":
        raise ValueError("only draft invoices can be issued")
    if invoice[1] < issue_date:
        raise ValueError("due_date cannot precede issue_date")

    subscriber = connection.execute(
        """
        SELECT full_name, username
          FROM subscribers
         WHERE tenant_id = %s AND id = %s
        """,
        (tenant_id, invoice[2]),
    ).fetchone()
    if subscriber is None:
        raise LookupError("invoice subscriber no longer exists")

    line_rows = connection.execute(
        """
        SELECT id, quantity, unit_price, discount_amount, tax_rate,
               service_plan_id, currency
          FROM invoice_lines
         WHERE tenant_id = %s AND invoice_id = %s
         ORDER BY line_number
         FOR UPDATE
        """,
        (tenant_id, invoice_id),
    ).fetchall()
    if not line_rows:
        raise ValueError("an invoice must contain at least one line")

    totals = [_ZERO, _ZERO, _ZERO, _ZERO]
    for line_id, quantity, stored_price, discount, tax_rate, plan_id, currency in line_rows:
        if currency != invoice[3]:
            raise ValueError("all invoice lines must use the invoice currency")
        unit_price = stored_price
        plan_code = plan_name = None
        if plan_id is not None:
            plan = connection.execute(
                """
                SELECT code, name, price, currency, enabled
                  FROM service_plans
                 WHERE tenant_id = %s AND id = %s
                 FOR SHARE
                """,
                (tenant_id, plan_id),
            ).fetchone()
            if plan is None or not plan[4]:
                raise ValueError("a linked service plan is no longer available")
            plan_code, plan_name, unit_price, plan_currency, _enabled = plan
            if plan_currency != invoice[3]:
                raise ValueError("service plan currency changed after draft creation")
            unit_price = _money(unit_price)
        gross = _money(_quantity(quantity) * _money(unit_price))
        discount = _money(discount)
        if discount > gross:
            raise ValueError("updated service plan price is below the draft discount")
        tax = _money((gross - discount) * _rate(tax_rate))
        line_total = _money(gross - discount + tax)
        totals = [
            totals[0] + gross,
            totals[1] + discount,
            totals[2] + tax,
            totals[3] + line_total,
        ]
        connection.execute(
            """
            UPDATE invoice_lines
               SET unit_price = %s, plan_code_snapshot = %s,
                   plan_name_snapshot = %s, tax_amount = %s, line_total = %s
             WHERE tenant_id = %s AND invoice_id = %s AND id = %s
            """,
            (
                unit_price, plan_code, plan_name, tax, line_total,
                tenant_id, invoice_id, line_id,
            ),
        )

    subtotal, discount_total, tax_total, total = (
        _money(value) for value in totals
    )
    if total <= 0:
        raise ValueError("zero-value invoices cannot be issued")
    year = issue_date.year
    if year < 2000:
        raise ValueError("invoice issue year must be 2000 or later")
    next_value = connection.execute(
        """
        INSERT INTO invoice_number_counters (tenant_id, numbering_year, next_value)
        VALUES (%s, %s, 2)
        ON CONFLICT (tenant_id, numbering_year)
        DO UPDATE SET next_value = invoice_number_counters.next_value + 1
        RETURNING next_value - 1
        """,
        (tenant_id, year),
    ).fetchone()[0]
    number = f"INV-{year}-{next_value:06d}"

    profile = connection.execute(
        """
        SELECT ar.id, ar.account_type, ar.is_active,
               revenue.id, revenue.account_type, revenue.is_active,
               tax.id, tax.account_type, tax.is_active
          FROM invoice_posting_profiles profile
          JOIN chart_of_accounts ar
            ON ar.tenant_id = profile.tenant_id
           AND ar.id = profile.receivable_account_id
           AND ar.currency = profile.currency
          JOIN chart_of_accounts revenue
            ON revenue.tenant_id = profile.tenant_id
           AND revenue.id = profile.service_revenue_account_id
           AND revenue.currency = profile.currency
          LEFT JOIN chart_of_accounts tax
            ON tax.tenant_id = profile.tenant_id
           AND tax.id = profile.tax_payable_account_id
           AND tax.currency = profile.currency
         WHERE profile.tenant_id = %s AND profile.currency = %s
        """,
        (tenant_id, invoice[3]),
    ).fetchone()
    if profile is None:
        raise ValueError("configure an invoice posting profile before issuing invoices")
    if profile[1] != "asset" or not profile[2]:
        raise ValueError("invoice receivable account must be an active asset account")
    if profile[4] != "revenue" or not profile[5]:
        raise ValueError("invoice revenue account must be an active revenue account")
    if tax_total > 0 and (
        profile[6] is None or profile[7] != "liability" or not profile[8]
    ):
        raise ValueError("taxed invoices require an active tax payable liability account")

    revenue_amount = _money(subtotal - discount_total)
    journal_id = str(uuid4())
    issued_at = datetime.now(UTC)
    connection.execute(
        """
        INSERT INTO journal_entries (
            id, tenant_id, reference, description, effective_at, status
        ) VALUES (%s, %s, %s, %s, %s, 'draft')
        """,
        (
            journal_id, tenant_id, number,
            f"Invoice {number} issued to {subscriber[1]}", issued_at,
        ),
    )
    journal_lines = [(profile[0], "debit", total)]
    if revenue_amount > 0:
        journal_lines.append((profile[3], "credit", revenue_amount))
    if tax_total > 0:
        journal_lines.append((profile[6], "credit", tax_total))
    for line_number, (account_id, side, amount) in enumerate(journal_lines, start=1):
        connection.execute(
            """
            INSERT INTO journal_lines (
                id, tenant_id, journal_entry_id, account_id,
                line_number, side, amount, currency, memo
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                str(uuid4()), tenant_id, journal_id, account_id,
                line_number, side, amount, invoice[3], "Invoice issue posting",
            ),
        )
    connection.execute(
        "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
        (tenant_id, journal_id),
    )
    connection.execute(
        """
        UPDATE invoices
           SET status = 'issued', invoice_number = %s, issue_date = %s,
               issued_at = %s, journal_entry_id = %s,
               customer_name_snapshot = %s, customer_username_snapshot = %s,
               subtotal = %s, discount_total = %s, tax_total = %s, total = %s
         WHERE tenant_id = %s AND id = %s
        """,
        (
            number, issue_date, issued_at, journal_id, subscriber[0], subscriber[1],
            subtotal, discount_total, tax_total, total, tenant_id, invoice_id,
        ),
    )
    return get_invoice(connection, tenant_id=tenant_id, invoice_id=invoice_id)


def void_invoice(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    invoice_id: str,
    voided_by: str,
    idempotency_key: str,
    reason: str,
) -> dict[str, object]:
    """Void an issued, wholly unsettled invoice with an exact linked journal reversal."""
    from uuid import UUID

    tenant_id, invoice_id, voided_by = (
        str(UUID(tenant_id)), str(UUID(invoice_id)), str(UUID(voided_by))
    )
    if not isinstance(idempotency_key, str) or not 8 <= len(idempotency_key) <= 128:
        raise ValueError("idempotency_key must contain 8 to 128 characters")
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
        raise ValueError("reason must contain 3 to 500 characters")
    reason = reason.strip()
    digest_payload = {
        "tenant_id": tenant_id,
        "invoice_id": invoice_id,
        "voided_by": voided_by,
        "reason": reason,
    }
    digest = hashlib.sha256(
        json.dumps(digest_payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()

    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"invoice-void:{tenant_id}:{idempotency_key}",),
    )
    prior = connection.execute(
        """
        SELECT invoice_id, request_digest
          FROM invoice_void_events
         WHERE tenant_id = %s AND idempotency_key = %s
        """,
        (tenant_id, idempotency_key),
    ).fetchone()
    if prior is not None:
        if str(prior[0]) != invoice_id or prior[1] != digest:
            raise ValueError("idempotency_key was already used for a different void request")
        return get_invoice(connection, tenant_id=tenant_id, invoice_id=invoice_id)

    invoice = connection.execute(
        """
        SELECT status, invoice_number, currency, journal_entry_id
          FROM invoices
         WHERE tenant_id = %s AND id = %s
         FOR UPDATE
        """,
        (tenant_id, invoice_id),
    ).fetchone()
    if invoice is None:
        raise LookupError("invoice not found in the active tenant")
    if invoice[0] != "issued":
        raise ValueError("only issued invoices can be voided")
    invoice_number, currency, original_journal_id = invoice[1], invoice[2], invoice[3]

    if connection.execute(
        """
        SELECT EXISTS (
            SELECT 1 FROM payment_allocations
             WHERE tenant_id = %s AND invoice_id = %s
        ) OR EXISTS (
            SELECT 1 FROM credit_notes
             WHERE tenant_id = %s AND invoice_id = %s
        ) OR EXISTS (
            SELECT 1 FROM debit_notes
             WHERE tenant_id = %s AND invoice_id = %s
        )
        """,
        (tenant_id, invoice_id, tenant_id, invoice_id, tenant_id, invoice_id),
    ).fetchone()[0]:
        raise ValueError(
            "invoice has settlement or adjustment history and must be corrected with credit notes"
        )

    original = connection.execute(
        """
        SELECT status, reversal_of
          FROM journal_entries
         WHERE tenant_id = %s AND id = %s
         FOR UPDATE
        """,
        (tenant_id, original_journal_id),
    ).fetchone()
    if original is None or original[0] != "posted" or original[1] is not None:
        raise ValueError("invoice journal is not eligible for reversal")

    original_lines = connection.execute(
        """
        SELECT account_id, side, amount, currency, memo
          FROM journal_lines
         WHERE tenant_id = %s AND journal_entry_id = %s
         ORDER BY line_number
        """,
        (tenant_id, original_journal_id),
    ).fetchall()
    if len(original_lines) < 2 or any(line[3] != currency for line in original_lines):
        raise ValueError("invoice journal lines are incomplete or have inconsistent currency")

    voided_at = datetime.now(UTC)
    reversal_id = str(uuid4())
    reference = f"VOID-{invoice_number}"
    connection.execute(
        """
        INSERT INTO journal_entries (
            id, tenant_id, reference, description, effective_at, status, reversal_of
        ) VALUES (%s, %s, %s, %s, %s, 'draft', %s)
        """,
        (
            reversal_id, tenant_id, reference,
            f"Void invoice {invoice_number}", voided_at, original_journal_id,
        ),
    )
    for line_number, (account_id, side, amount, line_currency, memo) in enumerate(
        original_lines, start=1
    ):
        connection.execute(
            """
            INSERT INTO journal_lines (
                id, tenant_id, journal_entry_id, account_id,
                line_number, side, amount, currency, memo
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                str(uuid4()), tenant_id, reversal_id, account_id, line_number,
                "credit" if side == "debit" else "debit", amount, line_currency,
                f"Invoice void reversal: {memo}" if memo else "Invoice void reversal",
            ),
        )
    connection.execute(
        """
        UPDATE journal_entries SET status = 'reversed'
         WHERE tenant_id = %s AND id = %s AND status = 'posted'
        """,
        (tenant_id, original_journal_id),
    )
    connection.execute(
        """
        UPDATE journal_entries SET status = 'posted'
         WHERE tenant_id = %s AND id = %s AND status = 'draft'
        """,
        (tenant_id, reversal_id),
    )
    connection.execute(
        """
        UPDATE invoices
           SET status = 'void', voided_at = %s, voided_by = %s,
               void_reason = %s, reversal_journal_entry_id = %s
         WHERE tenant_id = %s AND id = %s AND status = 'issued'
        """,
        (voided_at, voided_by, reason, reversal_id, tenant_id, invoice_id),
    )
    connection.execute(
        """
        INSERT INTO invoice_void_events (
            id, tenant_id, invoice_id, original_journal_entry_id,
            reversal_journal_entry_id, voided_by, voided_at, reason,
            idempotency_key, request_digest
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            str(uuid4()), tenant_id, invoice_id, original_journal_id,
            reversal_id, voided_by, voided_at, reason, idempotency_key, digest,
        ),
    )
    return get_invoice(connection, tenant_id=tenant_id, invoice_id=invoice_id)


def get_invoice(
    connection: psycopg.Connection, *, tenant_id: str, invoice_id: str
) -> dict[str, object]:
    """Return an invoice and its ordered lines, always scoped by tenant."""
    from uuid import UUID

    tenant_id, invoice_id = str(UUID(tenant_id)), str(UUID(invoice_id))
    row = connection.execute(
        """
        SELECT id, subscriber_id, invoice_number, status, currency,
               customer_name_snapshot, customer_username_snapshot, issue_date,
               due_date, service_period_start, service_period_end, subtotal,
               discount_total, tax_total, total, created_at, issued_at,
               journal_entry_id, voided_at, voided_by, void_reason,
               reversal_journal_entry_id
          FROM invoices
         WHERE tenant_id = %s AND id = %s
        """,
        (tenant_id, invoice_id),
    ).fetchone()
    if row is None:
        raise LookupError("invoice not found in the active tenant")
    line_rows = connection.execute(
        """
        SELECT id, line_number, description_snapshot, plan_code_snapshot,
               plan_name_snapshot, quantity, unit_price, discount_amount,
               tax_rate, tax_amount, line_total, currency
          FROM invoice_lines
         WHERE tenant_id = %s AND invoice_id = %s
         ORDER BY line_number
        """,
        (tenant_id, invoice_id),
    ).fetchall()
    keys = (
        "id", "subscriber_id", "invoice_number", "status", "currency",
        "customer_name", "customer_username", "issue_date", "due_date",
        "service_period_start", "service_period_end", "subtotal",
        "discount_total", "tax_total", "total", "created_at", "issued_at",
        "journal_entry_id", "voided_at", "voided_by", "void_reason",
        "reversal_journal_entry_id",
    )
    line_keys = (
        "id", "line_number", "description", "plan_code", "plan_name",
        "quantity", "unit_price", "discount_amount", "tax_rate",
        "tax_amount", "line_total", "currency",
    )
    return dict(zip(keys, row)) | {
        "lines": [dict(zip(line_keys, line)) for line in line_rows]
    }



def list_invoices(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    status: str | None = None,
    subscriber_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, object]:
    """List invoice summaries with strict tenant scope and bounded pagination."""
    from uuid import UUID

    tenant_id = str(UUID(tenant_id))
    if status not in {None, "draft", "issued", "void"}:
        raise ValueError("status must be draft, issued or void")
    if subscriber_id is not None:
        subscriber_id = str(UUID(subscriber_id))
    if not 1 <= limit <= 100 or not 0 <= offset <= 1_000_000:
        raise ValueError("invoice pagination is outside the allowed bounds")
    filters = ["tenant_id = %s"]
    params: list[object] = [tenant_id]
    if status is not None:
        filters.append("status = %s")
        params.append(status)
    if subscriber_id is not None:
        filters.append("subscriber_id = %s")
        params.append(subscriber_id)
    where = " AND ".join(filters)
    total_count = connection.execute(
        f"SELECT COUNT(*) FROM invoices WHERE {where}", params
    ).fetchone()[0]
    rows = connection.execute(
        f"""
        SELECT id, invoice_number, status, currency, customer_name_snapshot,
               customer_username_snapshot, issue_date, due_date, total,
               created_at, issued_at, voided_at, void_reason
          FROM invoices
         WHERE {where}
         ORDER BY created_at DESC, id DESC
         LIMIT %s OFFSET %s
        """,
        (*params, limit, offset),
    ).fetchall()
    keys = (
        "id", "invoice_number", "status", "currency", "customer_name",
        "customer_username", "issue_date", "due_date", "total",
        "created_at", "issued_at", "voided_at", "void_reason",
    )
    return {
        "items": [dict(zip(keys, row)) for row in rows],
        "total": total_count,
        "limit": limit,
        "offset": offset,
    }
