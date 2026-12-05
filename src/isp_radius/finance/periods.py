"""Immutable fiscal-period closure and tenant-scoped trial-balance reports."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

import psycopg


def _uuid(value: str) -> str:
    return str(UUID(value))


def _trial_balance_totals(rows: list[dict[str, object]]) -> dict[str, dict[str, object]]:
    totals: dict[str, dict[str, object]] = {}
    for row in rows:
        currency = str(row["currency"])
        bucket = totals.setdefault(
            currency,
            {
                "debit_total": Decimal("0.0000"),
                "credit_total": Decimal("0.0000"),
                "debit_balance": Decimal("0.0000"),
                "credit_balance": Decimal("0.0000"),
            },
        )
        for key in bucket:
            bucket[key] += row[key]
    for bucket in totals.values():
        bucket["balanced"] = bucket["debit_balance"] == bucket["credit_balance"]
    return totals


def close_fiscal_period(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    closed_by: str,
    period_start: date,
    period_end: date,
    reason: str,
) -> dict[str, object]:
    """Close a non-overlapping tenant-local date range and capture its trial balance."""
    tenant_id, closed_by = _uuid(tenant_id), _uuid(closed_by)
    if not isinstance(period_start, date) or not isinstance(period_end, date):
        raise ValueError("fiscal period boundaries must be dates")
    if period_start > period_end:
        raise ValueError("fiscal period start must not be after its end")
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
        raise ValueError("fiscal period close reason must contain 3 to 500 characters")
    reason = reason.strip()

    with connection.transaction():
        tenant = connection.execute(
            "SELECT timezone FROM tenants WHERE id = %s FOR UPDATE",
            (tenant_id,),
        ).fetchone()
        if tenant is None:
            raise LookupError("tenant not found")
        tenant_timezone = tenant[0]
        if connection.execute(
            "SELECT 1 FROM pg_timezone_names WHERE name = %s",
            (tenant_timezone,),
        ).fetchone() is None:
            raise ValueError("tenant timezone is not a recognized IANA timezone")

        tenant_today = connection.execute(
            "SELECT (clock_timestamp() AT TIME ZONE %s)::date",
            (tenant_timezone,),
        ).fetchone()[0]
        if period_end >= tenant_today:
            raise ValueError("only completed fiscal periods can be closed")

        existing = connection.execute(
            """
            SELECT id FROM fiscal_period_closures
             WHERE tenant_id = %s AND period_start = %s AND period_end = %s
            """,
            (tenant_id, period_start, period_end),
        ).fetchone()
        if existing is not None:
            result = get_fiscal_period_closure(
                connection, tenant_id=tenant_id, closure_id=str(existing[0])
            )
            result["created"] = False
            return result

        closure_id = str(uuid4())
        try:
            connection.execute(
                """
                INSERT INTO fiscal_period_closures (
                    id, tenant_id, period_start, period_end,
                    timezone_snapshot, close_reason, closed_by
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    closure_id, tenant_id, period_start, period_end,
                    tenant_timezone, reason, closed_by,
                ),
            )
        except psycopg.errors.RaiseException as exc:
            raise ValueError(str(exc).splitlines()[0]) from exc
        result = get_fiscal_period_closure(
            connection, tenant_id=tenant_id, closure_id=closure_id
        )
        result["created"] = True
        return result


def get_fiscal_period_closure(
    connection: psycopg.Connection, *, tenant_id: str, closure_id: str
) -> dict[str, object]:
    row = connection.execute(
        """
        SELECT id, period_start, period_end, timezone_snapshot,
               close_reason, closed_by, closed_at
          FROM fiscal_period_closures
         WHERE tenant_id = %s AND id = %s
        """,
        (_uuid(tenant_id), _uuid(closure_id)),
    ).fetchone()
    if row is None:
        raise LookupError("fiscal-period closure not found in the active tenant")
    keys = (
        "id", "period_start", "period_end", "timezone",
        "close_reason", "closed_by", "closed_at",
    )
    return dict(zip(keys, row, strict=True))


def list_fiscal_period_closures(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, object]:
    tenant_id = _uuid(tenant_id)
    if not 1 <= limit <= 500 or not 0 <= offset <= 1_000_000:
        raise ValueError("fiscal-period pagination is outside the supported range")
    total = connection.execute(
        "SELECT COUNT(*) FROM fiscal_period_closures WHERE tenant_id = %s",
        (tenant_id,),
    ).fetchone()[0]
    rows = connection.execute(
        """
        SELECT id, period_start, period_end, timezone_snapshot,
               close_reason, closed_by, closed_at
          FROM fiscal_period_closures
         WHERE tenant_id = %s
         ORDER BY period_start DESC, period_end DESC, id DESC
         LIMIT %s OFFSET %s
        """,
        (tenant_id, limit, offset),
    ).fetchall()
    keys = (
        "id", "period_start", "period_end", "timezone",
        "close_reason", "closed_by", "closed_at",
    )
    return {
        "items": [dict(zip(keys, row, strict=True)) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def get_fiscal_period_trial_balance(
    connection: psycopg.Connection, *, tenant_id: str, closure_id: str
) -> dict[str, object]:
    tenant_id, closure_id = _uuid(tenant_id), _uuid(closure_id)
    closure = get_fiscal_period_closure(
        connection, tenant_id=tenant_id, closure_id=closure_id
    )
    rows = connection.execute(
        """
        SELECT account_id, account_code_snapshot, account_name_snapshot,
               account_type_snapshot, currency, debit_total, credit_total,
               debit_balance, credit_balance
          FROM fiscal_period_close_balances
         WHERE tenant_id = %s AND closure_id = %s
         ORDER BY currency, account_code_snapshot, account_id
        """,
        (tenant_id, closure_id),
    ).fetchall()
    keys = (
        "account_id", "account_code", "account_name", "account_type",
        "currency", "debit_total", "credit_total", "debit_balance", "credit_balance",
    )
    items = [dict(zip(keys, row, strict=True)) for row in rows]
    totals = _trial_balance_totals(items)
    return {
        "closure": closure,
        "items": items,
        "totals_by_currency": totals,
        "balanced": all(item["balanced"] for item in totals.values()),
    }


def get_live_trial_balance(
    connection: psycopg.Connection, *, tenant_id: str, as_of: date
) -> dict[str, object]:
    tenant_id = _uuid(tenant_id)
    if not isinstance(as_of, date):
        raise ValueError("trial-balance as-of value must be a date")
    tenant = connection.execute(
        "SELECT timezone FROM tenants WHERE id = %s",
        (tenant_id,),
    ).fetchone()
    if tenant is None:
        raise LookupError("tenant not found")
    if connection.execute(
        "SELECT 1 FROM pg_timezone_names WHERE name = %s",
        (tenant[0],),
    ).fetchone() is None:
        raise ValueError("tenant timezone is not a recognized IANA timezone")

    rows = connection.execute(
        """
        SELECT account.id, account.code, account.name, account.account_type,
               account.currency,
               COALESCE(SUM(line.amount) FILTER (
                   WHERE entry.id IS NOT NULL AND line.side = 'debit'
               ), 0) AS debit_total,
               COALESCE(SUM(line.amount) FILTER (
                   WHERE entry.id IS NOT NULL AND line.side = 'credit'
               ), 0) AS credit_total,
               GREATEST(
                   COALESCE(SUM(line.amount) FILTER (
                       WHERE entry.id IS NOT NULL AND line.side = 'debit'
                   ), 0)
                   -
                   COALESCE(SUM(line.amount) FILTER (
                       WHERE entry.id IS NOT NULL AND line.side = 'credit'
                   ), 0),
                   0
               ) AS debit_balance,
               GREATEST(
                   COALESCE(SUM(line.amount) FILTER (
                       WHERE entry.id IS NOT NULL AND line.side = 'credit'
                   ), 0)
                   -
                   COALESCE(SUM(line.amount) FILTER (
                       WHERE entry.id IS NOT NULL AND line.side = 'debit'
                   ), 0),
                   0
               ) AS credit_balance
          FROM chart_of_accounts account
          JOIN tenants tenant ON tenant.id = account.tenant_id
          LEFT JOIN journal_lines line
            ON line.tenant_id = account.tenant_id
           AND line.account_id = account.id
           AND line.currency = account.currency
          LEFT JOIN journal_entries entry
            ON entry.tenant_id = line.tenant_id
           AND entry.id = line.journal_entry_id
           AND entry.status IN ('posted', 'reversed')
           AND entry.effective_at < ((%s + 1)::timestamp AT TIME ZONE tenant.timezone)
         WHERE account.tenant_id = %s
         GROUP BY account.id, account.code, account.name,
                  account.account_type, account.currency
         ORDER BY account.currency, account.code, account.id
        """,
        (as_of, tenant_id),
    ).fetchall()
    keys = (
        "account_id", "account_code", "account_name", "account_type",
        "currency", "debit_total", "credit_total", "debit_balance", "credit_balance",
    )
    items = [dict(zip(keys, row, strict=True)) for row in rows]
    totals = _trial_balance_totals(items)
    return {
        "as_of": as_of,
        "items": items,
        "totals_by_currency": totals,
        "balanced": all(item["balanced"] for item in totals.values()),
    }
