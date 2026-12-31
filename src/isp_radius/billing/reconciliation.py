"""Canonical CSV import and controlled matching for bank settlement statements."""
from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import PurePosixPath
from uuid import UUID, uuid4

import psycopg

_MAX_FILE_BYTES = 5 * 1024 * 1024
_MAX_ROWS = 10_000
_MONEY = Decimal("0.0001")
_HEADERS = (
    "transaction_date",
    "direction",
    "amount",
    "currency",
    "reference",
    "external_transaction_id",
    "description",
)


def _uuid(value: str) -> str:
    return str(UUID(value))


def _digest(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _parse_csv(
    csv_bytes: bytes,
) -> tuple[list[dict[str, object]], str, date, date, Decimal, Decimal]:
    if not isinstance(csv_bytes, bytes) or not 1 <= len(csv_bytes) <= _MAX_FILE_BYTES:
        raise ValueError("statement CSV must be between 1 byte and 5 MiB")
    try:
        decoded = csv_bytes.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError:
        raise ValueError("statement CSV must use UTF-8 encoding") from None
    reader = csv.DictReader(io.StringIO(decoded, newline=""))
    if reader.fieldnames is None or tuple(reader.fieldnames) != _HEADERS:
        raise ValueError(f"statement CSV headers must be exactly: {','.join(_HEADERS)}")

    lines: list[dict[str, object]] = []
    currencies: set[str] = set()
    credit_total = Decimal("0.0000")
    debit_total = Decimal("0.0000")
    dates: list[date] = []
    seen_external_ids: set[str] = set()
    for line_number, row in enumerate(reader, start=1):
        if line_number > _MAX_ROWS:
            raise ValueError("statement CSV exceeds 10,000 rows")
        if None in row or any(value is None for value in row.values()):
            raise ValueError(f"statement CSV row {line_number} has missing or extra columns")
        try:
            transaction_date = date.fromisoformat(row["transaction_date"].strip())
        except ValueError:
            raise ValueError(f"statement CSV row {line_number} has an invalid ISO date") from None
        direction = row["direction"].strip().lower()
        if direction not in {"credit", "debit"}:
            raise ValueError(f"statement CSV row {line_number} direction must be credit or debit")
        try:
            amount = Decimal(row["amount"].strip())
        except (InvalidOperation, AttributeError):
            raise ValueError(f"statement CSV row {line_number} amount is invalid") from None
        if not amount.is_finite() or amount <= 0 or amount >= Decimal(1000000000000000):
            raise ValueError(f"statement CSV row {line_number} amount is outside supported bounds")
        try:
            normalized_amount = amount.quantize(_MONEY)
        except InvalidOperation:
            raise ValueError(f"statement CSV row {line_number} amount is invalid") from None
        if normalized_amount != amount:
            raise ValueError(f"statement CSV row {line_number} amount has more than four decimals")
        currency = row["currency"].strip()
        if (
            len(currency) != 3 or not currency.isascii()
            or not currency.isalpha() or currency != currency.upper()
        ):
            raise ValueError(
                f"statement CSV row {line_number} currency must be three uppercase letters"
            )
        reference = row["reference"].strip() or None
        external_id = row["external_transaction_id"].strip() or None
        if reference is None and external_id is None:
            raise ValueError(
                f"statement CSV row {line_number} requires a reference or external transaction ID"
            )
        if reference is not None and len(reference) > 160:
            raise ValueError(f"statement CSV row {line_number} reference exceeds 160 characters")
        if external_id is not None and len(external_id) > 160:
            raise ValueError(
                f"statement CSV row {line_number} external transaction ID exceeds 160 characters"
            )
        if external_id is not None and external_id in seen_external_ids:
            raise ValueError(
                f"statement CSV row {line_number} duplicates an external transaction ID"
            )
        if external_id is not None:
            seen_external_ids.add(external_id)
        description = row["description"].strip() or None
        if description is not None and len(description) > 500:
            raise ValueError(f"statement CSV row {line_number} description exceeds 500 characters")

        line_value = {
            "line_number": line_number,
            "transaction_date": transaction_date,
            "direction": direction,
            "amount": normalized_amount,
            "currency": currency,
            "reference": reference,
            "external_transaction_id": external_id,
            "description": description,
        }
        line_value["line_digest"] = _digest({
            key: (
                value.isoformat() if isinstance(value, date)
                else str(value) if isinstance(value, Decimal)
                else value
            )
            for key, value in line_value.items()
        })
        lines.append(line_value)
        currencies.add(currency)
        dates.append(transaction_date)
        if direction == "credit":
            credit_total += normalized_amount
        else:
            debit_total += normalized_amount

    if not lines:
        raise ValueError("statement CSV must contain at least one transaction row")
    if len(currencies) != 1:
        raise ValueError("one statement batch must contain exactly one currency")
    return lines, next(iter(currencies)), min(dates), max(dates), credit_total, debit_total


def import_statement_csv(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    account_id: str,
    imported_by: str,
    file_name: str,
    csv_bytes: bytes,
) -> dict[str, object]:
    """Import canonical CSV rows. The caller owns the PostgreSQL transaction."""
    tenant_id, account_id, imported_by = (
        _uuid(tenant_id), _uuid(account_id), _uuid(imported_by)
    )
    safe_name = PurePosixPath(file_name.replace("\\", "/")).name.strip()
    if (
        not safe_name or safe_name in {'.', '..'} or len(safe_name) > 255
        or any(ord(character) < 32 or ord(character) == 127 for character in safe_name)
    ):
        raise ValueError("statement file name must contain 1 to 255 characters")
    lines, currency, period_start, period_end, credit_total, debit_total = _parse_csv(csv_bytes)
    file_digest = hashlib.sha256(csv_bytes).hexdigest()
    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"statement-import:{tenant_id}:{account_id}:{file_digest}",),
    )

    account = connection.execute(
        """
        SELECT account_type, currency, is_active
          FROM chart_of_accounts
         WHERE tenant_id = %s AND id = %s
        """,
        (tenant_id, account_id),
    ).fetchone()
    if account is None:
        raise LookupError("statement settlement account not found in the active tenant")
    if account[0] != "asset" or not account[2] or account[1] != currency:
        raise ValueError(
            "statement settlement account must be an active asset account in the statement currency"
        )

    existing = connection.execute(
        """
        SELECT id FROM bank_statement_batches
         WHERE tenant_id = %s AND account_id = %s AND file_digest = %s
        """,
        (tenant_id, account_id, file_digest),
    ).fetchone()
    if existing is not None:
        result = get_statement_batch(
            connection, tenant_id=tenant_id, batch_id=str(existing[0])
        )
        result["created"] = False
        return result

    batch_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO bank_statement_batches (
            id, tenant_id, account_id, source_file_name, file_digest, currency,
            period_start, period_end, line_count, credit_total, debit_total, imported_by
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            batch_id, tenant_id, account_id, safe_name, file_digest, currency,
            period_start, period_end, len(lines), credit_total, debit_total, imported_by,
        ),
    )
    for line in lines:
        connection.execute(
            """
            INSERT INTO bank_statement_lines (
                id, tenant_id, batch_id, line_number, transaction_date,
                direction, amount, currency, reference, external_transaction_id,
                description, line_digest
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                str(uuid4()), tenant_id, batch_id, line["line_number"],
                line["transaction_date"], line["direction"], line["amount"],
                line["currency"], line["reference"], line["external_transaction_id"],
                line["description"], line["line_digest"],
            ),
        )
    result = get_statement_batch(connection, tenant_id=tenant_id, batch_id=batch_id)
    result["created"] = True
    return result


def get_statement_batch(
    connection: psycopg.Connection, *, tenant_id: str, batch_id: str
) -> dict[str, object]:
    row = connection.execute(
        """
        SELECT id, account_id, source_file_name, file_digest, currency,
               period_start, period_end, line_count, credit_total, debit_total,
               status, imported_by, imported_at, reconciled_by, reconciled_at
          FROM bank_statement_batches
         WHERE tenant_id = %s AND id = %s
        """,
        (_uuid(tenant_id), _uuid(batch_id)),
    ).fetchone()
    if row is None:
        raise LookupError("statement batch not found in the active tenant")
    keys = (
        "id", "account_id", "source_file_name", "file_digest", "currency",
        "period_start", "period_end", "line_count", "credit_total", "debit_total",
        "status", "imported_by", "imported_at", "reconciled_by", "reconciled_at",
    )
    return dict(zip(keys, row, strict=True))


def list_statement_lines(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    batch_id: str,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, object]:
    tenant_id, batch_id = _uuid(tenant_id), _uuid(batch_id)
    if not 1 <= limit <= 500 or not 0 <= offset <= 1_000_000:
        raise ValueError("statement line pagination is outside the supported range")
    if connection.execute(
        "SELECT 1 FROM bank_statement_batches WHERE tenant_id = %s AND id = %s",
        (tenant_id, batch_id),
    ).fetchone() is None:
        raise LookupError("statement batch not found in the active tenant")
    total = connection.execute(
        "SELECT COUNT(*) FROM bank_statement_lines WHERE tenant_id = %s AND batch_id = %s",
        (tenant_id, batch_id),
    ).fetchone()[0]
    rows = connection.execute(
        """
        SELECT line.id, line.line_number, line.transaction_date, line.direction,
               line.amount, line.currency, line.reference, line.external_transaction_id,
               line.description, active_match.id, active_match.source_type, active_match.payment_id,
               active_match.refund_id, active_match.match_method,
               active_match.match_reason, active_match.status
          FROM bank_statement_lines line
          LEFT JOIN bank_statement_line_matches active_match
            ON active_match.tenant_id = line.tenant_id
           AND active_match.statement_line_id = line.id AND active_match.status = 'matched'
         WHERE line.tenant_id = %s AND line.batch_id = %s
         ORDER BY line.line_number
         LIMIT %s OFFSET %s
        """,
        (tenant_id, batch_id, limit, offset),
    ).fetchall()
    keys = (
        "id", "line_number", "transaction_date", "direction", "amount", "currency",
        "reference", "external_transaction_id", "description", "match_id",
        "source_type", "payment_id", "refund_id", "match_method", "match_reason",
        "match_status",
    )
    return {
        "items": [dict(zip(keys, row, strict=True)) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def match_statement_line(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    batch_id: str,
    line_id: str,
    source_type: str,
    source_id: str,
    matched_by: str,
    method: str,
    reason: str,
) -> dict[str, object]:
    tenant_id, batch_id, line_id, matched_by, source_id = (
        _uuid(tenant_id), _uuid(batch_id), _uuid(line_id), _uuid(matched_by), _uuid(source_id)
    )
    if source_type not in {"payment", "refund"} or method not in {"manual", "automatic"}:
        raise ValueError("unsupported statement match source or method")
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
        raise ValueError("match reason must contain 3 to 500 characters")
    reason = reason.strip()

    batch = connection.execute(
        """
        SELECT status FROM bank_statement_batches
         WHERE tenant_id = %s AND id = %s
         FOR UPDATE
        """,
        (tenant_id, batch_id),
    ).fetchone()
    if batch is None:
        raise LookupError("statement batch not found in the active tenant")
    if batch[0] != "open":
        raise ValueError("reconciled statement batches cannot be changed")
    line = connection.execute(
        """
        SELECT 1 FROM bank_statement_lines
         WHERE tenant_id = %s AND batch_id = %s AND id = %s
         FOR UPDATE
        """,
        (tenant_id, batch_id, line_id),
    ).fetchone()
    if line is None:
        raise LookupError("statement line not found in the active batch")

    payment_id = source_id if source_type == "payment" else None
    refund_id = source_id if source_type == "refund" else None
    match_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO bank_statement_line_matches (
            id, tenant_id, statement_line_id, source_type, payment_id, refund_id,
            match_method, match_reason, matched_by, matched_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            match_id, tenant_id, line_id, source_type, payment_id, refund_id,
            method, reason, matched_by, datetime.now(UTC),
        ),
    )
    row = connection.execute(
        """
        SELECT id, statement_line_id, source_type, payment_id, refund_id,
               match_method, match_reason, matched_by, matched_at, status
          FROM bank_statement_line_matches
         WHERE tenant_id = %s AND id = %s
        """,
        (tenant_id, match_id),
    ).fetchone()
    keys = (
        "id", "statement_line_id", "source_type", "payment_id", "refund_id",
        "match_method", "match_reason", "matched_by", "matched_at", "status",
    )
    return dict(zip(keys, row, strict=True))


def auto_match_statement_batch(
    connection: psycopg.Connection, *, tenant_id: str, batch_id: str, actor_id: str
) -> dict[str, int]:
    tenant_id, batch_id, actor_id = _uuid(tenant_id), _uuid(batch_id), _uuid(actor_id)
    batch = connection.execute(
        """
        SELECT status, account_id, currency
          FROM bank_statement_batches
         WHERE tenant_id = %s AND id = %s
         FOR UPDATE
        """,
        (tenant_id, batch_id),
    ).fetchone()
    if batch is None:
        raise LookupError("statement batch not found in the active tenant")
    if batch[0] != "open":
        raise ValueError("reconciled statement batches cannot be changed")

    rows = connection.execute(
        """
        SELECT line.id, line.direction, line.amount, line.currency,
               line.reference, line.external_transaction_id
          FROM bank_statement_lines line
         WHERE line.tenant_id = %s AND line.batch_id = %s
           AND NOT EXISTS (
               SELECT 1 FROM bank_statement_line_matches active_match
                WHERE active_match.tenant_id = line.tenant_id
                  AND active_match.statement_line_id = line.id AND active_match.status = 'matched'
           )
         ORDER BY line.line_number
        """,
        (tenant_id, batch_id),
    ).fetchall()
    matched = 0
    ambiguous = 0
    for line_id, direction, amount, currency, reference, external_id in rows:
        if direction == "credit":
            candidates = connection.execute(
                """
                SELECT DISTINCT payment.id
                  FROM payments payment
                  JOIN journal_entries source_journal
                    ON source_journal.tenant_id = payment.tenant_id
                   AND source_journal.id = payment.journal_entry_id
                   AND source_journal.status = 'posted'
                  JOIN journal_lines settlement
                    ON settlement.tenant_id = payment.tenant_id
                   AND settlement.journal_entry_id = payment.journal_entry_id
                   AND settlement.side = 'debit'
                   AND settlement.amount = payment.amount
                   AND settlement.currency = payment.currency
                   AND settlement.account_id = %s
                 WHERE payment.tenant_id = %s AND payment.amount = %s
                   AND payment.currency = %s
                   AND (
                       payment.external_transaction_id = %s
                       OR payment.reference = %s
                   )
                   AND NOT EXISTS (
                       SELECT 1 FROM bank_statement_line_matches active_match
                        WHERE active_match.tenant_id = payment.tenant_id
                          AND active_match.source_type = 'payment'
                          AND active_match.payment_id = payment.id
                          AND active_match.status = 'matched'
                   )
                """,
                (
                    batch[1], tenant_id, amount, currency, external_id, reference,
                ),
            ).fetchall()
            source_type = "payment"
        else:
            candidates = connection.execute(
                """
                SELECT DISTINCT refund.id
                  FROM payment_refunds refund
                  JOIN journal_entries source_journal
                    ON source_journal.tenant_id = refund.tenant_id
                   AND source_journal.id = refund.journal_entry_id
                   AND source_journal.status = 'posted'
                  JOIN journal_lines settlement
                    ON settlement.tenant_id = refund.tenant_id
                   AND settlement.journal_entry_id = refund.journal_entry_id
                   AND settlement.side = 'credit'
                   AND settlement.amount = refund.amount
                   AND settlement.currency = refund.currency
                   AND settlement.account_id = %s
                 WHERE refund.tenant_id = %s AND refund.amount = %s
                   AND refund.currency = %s
                   AND (
                       refund.external_reference = %s
                       OR refund.external_reference = %s
                   )
                   AND NOT EXISTS (
                       SELECT 1 FROM bank_statement_line_matches active_match
                        WHERE active_match.tenant_id = refund.tenant_id
                          AND active_match.source_type = 'refund'
                          AND active_match.refund_id = refund.id
                          AND active_match.status = 'matched'
                   )
                """,
                (
                    batch[1], tenant_id, amount, currency, reference, external_id,
                ),
            ).fetchall()
            source_type = "refund"
        if len(candidates) != 1:
            if len(candidates) > 1:
                ambiguous += 1
            continue
        try:
            with connection.transaction():
                match_statement_line(
                    connection,
                    tenant_id=tenant_id,
                    batch_id=batch_id,
                    line_id=str(line_id),
                    source_type=source_type,
                    source_id=str(candidates[0][0]),
                    matched_by=actor_id,
                    method="automatic",
                    reason="Exact reference, amount, currency and settlement-account match",
                )
            matched += 1
        except psycopg.errors.UniqueViolation:
            continue
    return {"matched": matched, "ambiguous": ambiguous, "unmatched": len(rows) - matched}


def unmatch_statement_line(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    batch_id: str,
    line_id: str,
    unmatched_by: str,
    reason: str,
) -> dict[str, object]:
    tenant_id, batch_id, line_id, unmatched_by = (
        _uuid(tenant_id), _uuid(batch_id), _uuid(line_id), _uuid(unmatched_by)
    )
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
        raise ValueError("unmatch reason must contain 3 to 500 characters")
    batch = connection.execute(
        """
        SELECT status FROM bank_statement_batches
         WHERE tenant_id = %s AND id = %s
         FOR UPDATE
        """,
        (tenant_id, batch_id),
    ).fetchone()
    if batch is None:
        raise LookupError("statement batch not found in the active tenant")
    if batch[0] != "open":
        raise ValueError("reconciled statement batches cannot be changed")
    line = connection.execute(
        """
        SELECT 1 FROM bank_statement_lines
         WHERE tenant_id = %s AND batch_id = %s AND id = %s
         FOR UPDATE
        """,
        (tenant_id, batch_id, line_id),
    ).fetchone()
    if line is None:
        raise LookupError("statement line not found in the active batch")
    match = connection.execute(
        """
        SELECT id FROM bank_statement_line_matches
         WHERE tenant_id = %s AND statement_line_id = %s AND status = 'matched'
         FOR UPDATE
        """,
        (tenant_id, line_id),
    ).fetchone()
    if match is None:
        raise LookupError("active statement match not found")
    connection.execute(
        """
        UPDATE bank_statement_line_matches
           SET status = 'unmatched', unmatched_by = %s,
               unmatched_at = %s, unmatch_reason = %s
         WHERE tenant_id = %s AND id = %s
        """,
        (unmatched_by, datetime.now(UTC), reason.strip(), tenant_id, match[0]),
    )
    return {"match_id": str(match[0]), "status": "unmatched"}


def reconcile_statement_batch(
    connection: psycopg.Connection, *, tenant_id: str, batch_id: str, reconciled_by: str
) -> dict[str, object]:
    tenant_id, batch_id, reconciled_by = (
        _uuid(tenant_id), _uuid(batch_id), _uuid(reconciled_by)
    )
    with connection.transaction():
        current = connection.execute(
            """
            SELECT status FROM bank_statement_batches
             WHERE tenant_id = %s AND id = %s
             FOR UPDATE
            """,
            (tenant_id, batch_id),
        ).fetchone()
        if current is None:
            raise LookupError("statement batch not found in the active tenant")
        if current[0] == "reconciled":
            return get_statement_batch(connection, tenant_id=tenant_id, batch_id=batch_id)
        report = get_reconciliation_report(
            connection, tenant_id=tenant_id, batch_id=batch_id
        )
        if report["summary"]["unmatched_count"] != 0:
            raise ValueError("every statement line must be matched before reconciliation")
        try:
            connection.execute(
                """
                UPDATE bank_statement_batches
                   SET status = 'reconciled', reconciled_by = %s,
                       reconciled_at = clock_timestamp()
                 WHERE tenant_id = %s AND id = %s AND status = 'open'
                """,
                (reconciled_by, tenant_id, batch_id),
            )
        except psycopg.errors.RaiseException as exc:
            raise ValueError("every statement line must be matched before reconciliation") from exc
        result = get_statement_batch(connection, tenant_id=tenant_id, batch_id=batch_id)
        if result["status"] != "reconciled":
            raise ValueError("statement batch could not be reconciled")
        return result


def get_reconciliation_report(
    connection: psycopg.Connection, *, tenant_id: str, batch_id: str
) -> dict[str, object]:
    tenant_id, batch_id = _uuid(tenant_id), _uuid(batch_id)
    batch = get_statement_batch(connection, tenant_id=tenant_id, batch_id=batch_id)
    summary = connection.execute(
        """
        SELECT COUNT(*) AS line_count,
               COUNT(active_match.id) FILTER (
                   WHERE active_match.status = 'matched'
               ) AS matched_count,
               COUNT(*) FILTER (WHERE active_match.id IS NULL) AS unmatched_count,
               COALESCE(SUM(line.amount) FILTER (
                   WHERE line.direction = 'credit'
               ), 0) AS credit_total,
               COALESCE(SUM(line.amount) FILTER (WHERE line.direction = 'debit'), 0) AS debit_total,
               COALESCE(SUM(line.amount) FILTER (
                   WHERE line.direction = 'credit' AND active_match.status = 'matched'
               ), 0) AS matched_credit_total,
               COALESCE(SUM(line.amount) FILTER (
                   WHERE line.direction = 'debit' AND active_match.status = 'matched'
               ), 0) AS matched_debit_total,
               COALESCE(SUM(line.amount) FILTER (
                   WHERE line.direction = 'credit' AND active_match.id IS NULL
               ), 0) AS unmatched_credit_total,
               COALESCE(SUM(line.amount) FILTER (
                   WHERE line.direction = 'debit' AND active_match.id IS NULL
               ), 0) AS unmatched_debit_total
          FROM bank_statement_lines line
          LEFT JOIN bank_statement_line_matches active_match
            ON active_match.tenant_id = line.tenant_id
           AND active_match.statement_line_id = line.id AND active_match.status = 'matched'
         WHERE line.tenant_id = %s AND line.batch_id = %s
        """,
        (tenant_id, batch_id),
    ).fetchone()
    keys = (
        "line_count", "matched_count", "unmatched_count", "credit_total",
        "debit_total", "matched_credit_total", "matched_debit_total",
        "unmatched_credit_total", "unmatched_debit_total",
    )
    return {"batch": batch, "summary": dict(zip(keys, summary, strict=True))}


def list_statement_match_events(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    batch_id: str,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, object]:
    tenant_id, batch_id = _uuid(tenant_id), _uuid(batch_id)
    if not 1 <= limit <= 500 or not 0 <= offset <= 1_000_000:
        raise ValueError("statement match-event pagination is outside the supported range")
    if connection.execute(
        "SELECT 1 FROM bank_statement_batches WHERE tenant_id = %s AND id = %s",
        (tenant_id, batch_id),
    ).fetchone() is None:
        raise LookupError("statement batch not found in the active tenant")
    total = connection.execute(
        """
        SELECT COUNT(*)
          FROM bank_statement_match_events event
          JOIN bank_statement_lines line
            ON line.tenant_id = event.tenant_id AND line.id = event.statement_line_id
         WHERE event.tenant_id = %s AND line.batch_id = %s
        """,
        (tenant_id, batch_id),
    ).fetchone()[0]
    rows = connection.execute(
        """
        SELECT event.id, event.statement_line_id, event.match_id, event.event_type,
               event.source_type, event.payment_id, event.refund_id,
               event.actor_user_id, event.reason, event.created_at
          FROM bank_statement_match_events event
          JOIN bank_statement_lines line
            ON line.tenant_id = event.tenant_id AND line.id = event.statement_line_id
         WHERE event.tenant_id = %s AND line.batch_id = %s
         ORDER BY event.created_at DESC, event.id DESC
         LIMIT %s OFFSET %s
        """,
        (tenant_id, batch_id, limit, offset),
    ).fetchall()
    keys = (
        "id", "statement_line_id", "match_id", "event_type", "source_type",
        "payment_id", "refund_id", "actor_user_id", "reason", "created_at",
    )
    return {
        "items": [dict(zip(keys, row, strict=True)) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def list_statement_batches(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, object]:
    """List recent tenant-scoped bank statement batches for operator review."""
    tenant_id = _uuid(tenant_id)
    if not 1 <= limit <= 100 or not 0 <= offset <= 1_000_000:
        raise ValueError("statement batch pagination is outside the supported range")
    total = connection.execute(
        "SELECT COUNT(*) FROM bank_statement_batches WHERE tenant_id = %s",
        (tenant_id,),
    ).fetchone()[0]
    rows = connection.execute(
        """
        SELECT id, account_id, source_file_name, currency, period_start, period_end,
               line_count, credit_total, debit_total, status, imported_at, reconciled_at
          FROM bank_statement_batches
         WHERE tenant_id = %s
         ORDER BY imported_at DESC, id DESC
         LIMIT %s OFFSET %s
        """,
        (tenant_id, limit, offset),
    ).fetchall()
    keys = (
        "id", "account_id", "source_file_name", "currency", "period_start",
        "period_end", "line_count", "credit_total", "debit_total", "status",
        "imported_at", "reconciled_at",
    )
    return {
        "items": [dict(zip(keys, row, strict=True)) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }

