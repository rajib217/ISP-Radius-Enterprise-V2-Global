"""Read-only, tenant-scoped billing timeline for a subscriber."""
from __future__ import annotations

from uuid import UUID

from isp_radius.persistence.accounting_repository import Connection

_MAX_EVENTS = 100
_MAX_OFFSET = 1_000_000

_HISTORY = """
WITH events AS (
    SELECT
        'invoice'::text AS event_type,
        CASE WHEN i.status = 'void' THEN i.voided_at
             ELSE COALESCE(i.issued_at, i.created_at) END AS occurred_at,
        i.id AS event_id,
        COALESCE(i.invoice_number, 'Draft invoice') AS reference,
        i.status AS status,
        i.total AS amount,
        i.currency AS currency,
        NULL::text AS channel,
        NULL::text AS detail,
        NULL::text AS related_reference,
        NULL::text AS receipt_number
      FROM invoices i
     WHERE i.tenant_id = %s AND i.subscriber_id = %s

    UNION ALL

    SELECT
        'credit_note', note.issued_at, note.id, note.credit_note_number,
        'issued', note.amount, note.currency, NULL::text,
        note.reason, i.invoice_number, NULL::text
      FROM credit_notes note
      JOIN invoices i
        ON i.tenant_id = note.tenant_id AND i.id = note.invoice_id
     WHERE note.tenant_id = %s AND i.subscriber_id = %s

    UNION ALL

    SELECT
        'debit_note', note.issued_at, note.id, note.debit_note_number,
        'issued', note.amount, note.currency, NULL::text,
        note.reason, i.invoice_number, NULL::text
      FROM debit_notes note
      JOIN invoices i
        ON i.tenant_id = note.tenant_id AND i.id = note.invoice_id
     WHERE note.tenant_id = %s AND i.subscriber_id = %s

    UNION ALL

    SELECT
        'payment', p.confirmed_at, p.id, p.payment_number,
        'confirmed', p.amount, p.currency, p.channel,
        p.reference, NULL,
        receipt.receipt_number
      FROM payments p
      LEFT JOIN receipts receipt
        ON receipt.tenant_id = p.tenant_id
       AND receipt.payment_id = p.id
       AND receipt.source_type = 'payment'
     WHERE p.tenant_id = %s AND p.subscriber_id = %s

    UNION ALL

    SELECT
        'refund', r.refunded_at, r.id, r.external_reference,
        'refunded', r.amount, r.currency, r.refund_channel,
        r.reason, p.payment_number,
        receipt.receipt_number
      FROM payment_refunds r
      JOIN payments p
        ON p.tenant_id = r.tenant_id AND p.id = r.payment_id
      LEFT JOIN receipts receipt
        ON receipt.tenant_id = r.tenant_id
       AND receipt.refund_id = r.id
       AND receipt.source_type = 'refund'
     WHERE r.tenant_id = %s AND p.subscriber_id = %s

    UNION ALL

    SELECT
        'allocation', a.created_at, a.id, i.invoice_number,
        'allocated', a.amount, a.currency, NULL::text,
        a.reason, p.payment_number, NULL::text
      FROM payment_allocations a
      JOIN payments p
        ON p.tenant_id = a.tenant_id AND p.id = a.payment_id
      JOIN invoices i
        ON i.tenant_id = a.tenant_id AND i.id = a.invoice_id
     WHERE a.tenant_id = %s AND p.subscriber_id = %s

    UNION ALL

    SELECT
        'allocation_reversal', rev.created_at, rev.id, i.invoice_number,
        'reversed', rev.amount, rev.currency, NULL::text,
        rev.reason, p.payment_number, NULL::text
      FROM payment_allocation_reversals rev
      JOIN payment_allocations a
        ON a.tenant_id = rev.tenant_id AND a.id = rev.allocation_id
      JOIN payments p
        ON p.tenant_id = a.tenant_id AND p.id = a.payment_id
      JOIN invoices i
        ON i.tenant_id = a.tenant_id AND i.id = a.invoice_id
     WHERE rev.tenant_id = %s AND p.subscriber_id = %s
)
SELECT event_type, occurred_at, event_id, reference, status, amount,
       currency, channel, detail, related_reference, receipt_number
  FROM events
 ORDER BY occurred_at DESC, event_type ASC, event_id DESC
 LIMIT %s OFFSET %s
"""

_COUNT = """
SELECT
    (SELECT COUNT(*) FROM invoices
      WHERE tenant_id = %s AND subscriber_id = %s)
  + (SELECT COUNT(*) FROM credit_notes note
       JOIN invoices i ON i.tenant_id = note.tenant_id AND i.id = note.invoice_id
      WHERE note.tenant_id = %s AND i.subscriber_id = %s)
  + (SELECT COUNT(*) FROM debit_notes note
       JOIN invoices i ON i.tenant_id = note.tenant_id AND i.id = note.invoice_id
      WHERE note.tenant_id = %s AND i.subscriber_id = %s)
  + (SELECT COUNT(*) FROM payments
      WHERE tenant_id = %s AND subscriber_id = %s)
  + (SELECT COUNT(*) FROM payment_refunds r
       JOIN payments p ON p.tenant_id = r.tenant_id AND p.id = r.payment_id
      WHERE r.tenant_id = %s AND p.subscriber_id = %s)
  + (SELECT COUNT(*) FROM payment_allocations a
       JOIN payments p ON p.tenant_id = a.tenant_id AND p.id = a.payment_id
      WHERE a.tenant_id = %s AND p.subscriber_id = %s)
  + (SELECT COUNT(*) FROM payment_allocation_reversals rev
       JOIN payment_allocations a ON a.tenant_id = rev.tenant_id AND a.id = rev.allocation_id
       JOIN payments p ON p.tenant_id = a.tenant_id AND p.id = a.payment_id
      WHERE rev.tenant_id = %s AND p.subscriber_id = %s)
"""


def list_subscriber_billing_history(
    connection: Connection, *, tenant_id: str, subscriber_id: str,
    limit: int = 50, offset: int = 0,
) -> dict[str, object] | None:
    """List immutable invoice/payment/refund/settlement events for one tenant subscriber."""
    try:
        tenant = str(UUID(tenant_id))
        subscriber = str(UUID(subscriber_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("tenant_id and subscriber_id must be valid UUIDs") from exc
    if type(limit) is not int or not 1 <= limit <= _MAX_EVENTS:
        raise ValueError(f"limit must be between 1 and {_MAX_EVENTS}")
    if type(offset) is not int or not 0 <= offset <= _MAX_OFFSET:
        raise ValueError(f"offset must be between 0 and {_MAX_OFFSET}")

    cursor = connection.cursor()
    try:
        cursor.execute(
            "SELECT 1 FROM subscribers WHERE tenant_id = %s AND id = %s",
            (tenant, subscriber),
        )
        if cursor.fetchone() is None:
            return None
        params = (tenant, subscriber) * 7
        cursor.execute(_COUNT, params)
        total = int(cursor.fetchone()[0])
        cursor.execute(_HISTORY, (*params, limit + 1, offset))
        rows = cursor.fetchall()
        has_more = len(rows) > limit
        keys = (
            "event_type", "occurred_at", "id", "reference", "status",
            "amount", "currency", "channel", "detail", "related_reference",
            "receipt_number",
        )
        items = [
            {
                **dict(zip(keys, row, strict=True)),
                "id": str(row[2]),
                "occurred_at": row[1].isoformat(),
                "amount": str(row[5]),
            }
            for row in rows[:limit]
        ]
        return {
            "items": items, "total": total, "limit": limit,
            "offset": offset, "has_more": has_more,
        }
    finally:
        cursor.close()
