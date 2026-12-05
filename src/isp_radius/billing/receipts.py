"""Immutable, reprintable receipts for confirmed payments and recorded refunds."""
from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import psycopg


def _allocate_receipt_number(
    connection: psycopg.Connection, *, tenant_id: str, issued_at: datetime
) -> str:
    year = issued_at.year
    if year < 2000:
        raise ValueError("receipt issue year must be 2000 or later")
    next_value = connection.execute(
        """
        INSERT INTO receipt_number_counters (tenant_id, numbering_year, next_value)
        VALUES (%s, %s, 2)
        ON CONFLICT (tenant_id, numbering_year)
        DO UPDATE SET next_value = receipt_number_counters.next_value + 1
        RETURNING next_value - 1
        """,
        (tenant_id, year),
    ).fetchone()[0]
    return f"RCP-{year}-{next_value:06d}"


def _receipt_snapshot(
    *,
    subscriber_name: str,
    subscriber_username: str,
    payer_name: str | None,
) -> tuple[str, str, str | None]:
    name = subscriber_name.strip() or subscriber_username
    username = subscriber_username.strip()
    if not 1 <= len(name) <= 160 or not 1 <= len(username) <= 128:
        raise ValueError("subscriber receipt snapshot exceeds supported length")
    if payer_name is not None and len(payer_name) > 160:
        raise ValueError("payer name exceeds supported length")
    return name, username, payer_name


def get_receipt(
    connection: psycopg.Connection, *, tenant_id: str, receipt_id: str
) -> dict[str, object]:
    row = connection.execute(
        """
        SELECT id, receipt_number, source_type, payment_id, refund_id,
               subscriber_id, amount, currency, channel, provider, external_transaction_id,
               source_reference, source_reason, subscriber_name_snapshot,
               subscriber_username_snapshot,
               payer_name_snapshot, source_occurred_at, issued_at, issued_by,
               journal_entry_id, created_at
          FROM receipts
         WHERE tenant_id = %s AND id = %s
        """,
        (str(UUID(tenant_id)), str(UUID(receipt_id))),
    ).fetchone()
    if row is None:
        raise LookupError("receipt not found in the active tenant")
    keys = (
        "id", "receipt_number", "source_type", "payment_id", "refund_id",
        "subscriber_id", "amount", "currency", "channel", "provider",
        "external_transaction_id", "source_reference", "source_reason",
        "subscriber_name_snapshot", "subscriber_username_snapshot",
        "payer_name_snapshot", "source_occurred_at", "issued_at", "issued_by",
        "journal_entry_id", "created_at",
    )
    return dict(zip(keys, row, strict=True))


def get_payment_receipt(
    connection: psycopg.Connection, *, tenant_id: str, payment_id: str
) -> dict[str, object]:
    row = connection.execute(
        """
        SELECT id FROM receipts
         WHERE tenant_id = %s AND source_type = 'payment' AND payment_id = %s
        """,
        (str(UUID(tenant_id)), str(UUID(payment_id))),
    ).fetchone()
    if row is None:
        raise LookupError("payment receipt not found")
    return get_receipt(connection, tenant_id=tenant_id, receipt_id=str(row[0]))


def get_refund_receipt(
    connection: psycopg.Connection, *, tenant_id: str, refund_id: str
) -> dict[str, object]:
    row = connection.execute(
        """
        SELECT id FROM receipts
         WHERE tenant_id = %s AND source_type = 'refund' AND refund_id = %s
        """,
        (str(UUID(tenant_id)), str(UUID(refund_id))),
    ).fetchone()
    if row is None:
        raise LookupError("refund receipt not found")
    return get_receipt(connection, tenant_id=tenant_id, receipt_id=str(row[0]))


def issue_payment_receipt(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    payment_id: str,
    issued_by: str,
) -> dict[str, object]:
    """Create once or return the existing receipt for a confirmed payment."""
    tenant_id, payment_id, issued_by = (
        str(UUID(tenant_id)), str(UUID(payment_id)), str(UUID(issued_by))
    )
    payment = connection.execute(
        """
        SELECT p.subscriber_id, p.amount, p.currency, p.channel, p.provider,
               p.external_transaction_id, p.reference, p.reason, p.payer_name,
               p.received_at, p.journal_entry_id,
               COALESCE(NULLIF(btrim(s.full_name), ''), s.username), s.username
          FROM payments p
          JOIN subscribers s
            ON s.tenant_id = p.tenant_id AND s.id = p.subscriber_id
         WHERE p.tenant_id = %s AND p.id = %s
         FOR UPDATE OF p
        """,
        (tenant_id, payment_id),
    ).fetchone()
    if payment is None:
        raise LookupError("payment not found in the active tenant")

    existing = connection.execute(
        """
        SELECT id FROM receipts
         WHERE tenant_id = %s AND source_type = 'payment' AND payment_id = %s
        """,
        (tenant_id, payment_id),
    ).fetchone()
    if existing is not None:
        result = get_receipt(
            connection, tenant_id=tenant_id, receipt_id=str(existing[0])
        )
        result["created"] = False
        return result

    (
        subscriber_id, amount, currency, channel, provider, external_transaction_id,
        reference, reason, payer_name, received_at, journal_id, subscriber_name,
        subscriber_username,
    ) = payment
    name_snapshot, username_snapshot, payer_snapshot = _receipt_snapshot(
        subscriber_name=subscriber_name,
        subscriber_username=subscriber_username,
        payer_name=payer_name,
    )
    issued_at = datetime.now(UTC)
    receipt_id = str(uuid4())
    receipt_number = _allocate_receipt_number(
        connection, tenant_id=tenant_id, issued_at=issued_at
    )
    connection.execute(
        """
        INSERT INTO receipts (
            id, tenant_id, receipt_number, source_type, payment_id, refund_id,
            subscriber_id, amount, currency, channel, provider, external_transaction_id,
            source_reference, source_reason, subscriber_name_snapshot, subscriber_username_snapshot,
            payer_name_snapshot, source_occurred_at, issued_at, issued_by,
            journal_entry_id
        ) VALUES (%s, %s, %s, 'payment', %s, NULL, %s, %s, %s, %s, %s, %s, %s, %s,
                  %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            receipt_id, tenant_id, receipt_number, payment_id, subscriber_id,
            amount, currency, channel, provider, external_transaction_id, reference,
            reason, name_snapshot, username_snapshot, payer_snapshot, received_at,
            issued_at, issued_by, journal_id,
        ),
    )
    result = get_receipt(connection, tenant_id=tenant_id, receipt_id=receipt_id)
    result["created"] = True
    return result


def issue_refund_receipt(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    refund_id: str,
    issued_by: str,
) -> dict[str, object]:
    """Create once or return the existing receipt for an already-recorded refund."""
    tenant_id, refund_id, issued_by = (
        str(UUID(tenant_id)), str(UUID(refund_id)), str(UUID(issued_by))
    )
    refund_source = connection.execute(
        """
        SELECT payment_id FROM payment_refunds
         WHERE tenant_id = %s AND id = %s
        """,
        (tenant_id, refund_id),
    ).fetchone()
    if refund_source is None:
        raise LookupError("payment refund not found in the active tenant")
    payment_id = str(refund_source[0])
    payment = connection.execute(
        """
        SELECT p.subscriber_id, p.payer_name, p.provider, p.external_transaction_id,
               COALESCE(NULLIF(btrim(s.full_name), ''), s.username), s.username
          FROM payments p
          JOIN subscribers s
            ON s.tenant_id = p.tenant_id AND s.id = p.subscriber_id
         WHERE p.tenant_id = %s AND p.id = %s
         FOR UPDATE OF p
        """,
        (tenant_id, payment_id),
    ).fetchone()
    if payment is None:
        raise LookupError("original payment not found in the active tenant")

    existing = connection.execute(
        """
        SELECT id FROM receipts
         WHERE tenant_id = %s AND source_type = 'refund' AND refund_id = %s
        """,
        (tenant_id, refund_id),
    ).fetchone()
    if existing is not None:
        result = get_receipt(
            connection, tenant_id=tenant_id, receipt_id=str(existing[0])
        )
        result["created"] = False
        return result

    refund = connection.execute(
        """
        SELECT payment_id, amount, currency, refund_channel, external_reference,
               reason, refunded_at, journal_entry_id
          FROM payment_refunds
         WHERE tenant_id = %s AND id = %s
        """,
        (tenant_id, refund_id),
    ).fetchone()
    if refund is None or str(refund[0]) != payment_id:
        raise LookupError("payment refund not found in the active tenant")

    payment_receipt = connection.execute(
        """
        SELECT subscriber_name_snapshot, subscriber_username_snapshot,
               payer_name_snapshot
          FROM receipts
         WHERE tenant_id = %s AND source_type = 'payment' AND payment_id = %s
        """,
        (tenant_id, payment_id),
    ).fetchone()
    if payment_receipt is not None:
        name_snapshot, username_snapshot, payer_snapshot = payment_receipt
    else:
        name_snapshot, username_snapshot, payer_snapshot = _receipt_snapshot(
            subscriber_name=payment[4],
            subscriber_username=payment[5],
            payer_name=payment[1],
        )

    issued_at = datetime.now(UTC)
    receipt_id = str(uuid4())
    receipt_number = _allocate_receipt_number(
        connection, tenant_id=tenant_id, issued_at=issued_at
    )
    connection.execute(
        """
        INSERT INTO receipts (
            id, tenant_id, receipt_number, source_type, payment_id, refund_id,
            subscriber_id, amount, currency, channel, provider, external_transaction_id,
            source_reference, source_reason, subscriber_name_snapshot, subscriber_username_snapshot,
            payer_name_snapshot, source_occurred_at, issued_at, issued_by,
            journal_entry_id
        ) VALUES (%s, %s, %s, 'refund', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                  %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            receipt_id, tenant_id, receipt_number, payment_id, refund_id,
            payment[0], refund[1], refund[2], refund[3], payment[2], payment[3],
            refund[4], refund[5], name_snapshot, username_snapshot, payer_snapshot,
            refund[6], issued_at, issued_by, refund[7],
        ),
    )
    result = get_receipt(connection, tenant_id=tenant_id, receipt_id=receipt_id)
    result["created"] = True
    return result
