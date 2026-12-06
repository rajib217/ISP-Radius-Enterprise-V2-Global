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


def _closing_journal_lines(
    rows: list[tuple[object, str, Decimal, Decimal]],
    *,
    retained_earnings_account_id: str,
) -> tuple[list[tuple[str, str, Decimal]], Decimal]:
    """Build balanced lines that zero revenue/expense accounts into equity."""
    lines: list[tuple[str, str, Decimal]] = []
    net_income = Decimal("0.0000")
    for account_id, account_type, debit_total, credit_total in rows:
        if account_type == "revenue":
            normal_balance = credit_total - debit_total
            net_income += normal_balance
            side = "debit" if normal_balance > 0 else "credit"
        elif account_type == "expense":
            normal_balance = debit_total - credit_total
            net_income -= normal_balance
            side = "credit" if normal_balance > 0 else "debit"
        else:
            raise ValueError("closing journals may contain only revenue and expense accounts")
        if normal_balance:
            lines.append((str(account_id), side, abs(normal_balance)))
    if net_income > 0:
        lines.append((retained_earnings_account_id, "credit", net_income))
    elif net_income < 0:
        lines.append((retained_earnings_account_id, "debit", -net_income))
    return lines, net_income


def configure_fiscal_period_closing_profile(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    currency: str,
    retained_earnings_account_id: str,
    updated_by: str,
) -> dict[str, object]:
    tenant_id, updated_by = _uuid(tenant_id), _uuid(updated_by)
    account_id = _uuid(retained_earnings_account_id)
    if (
        not isinstance(currency, str)
        or len(currency) != 3
        or not currency.isalpha()
        or currency.upper() != currency
        or not currency.isascii()
    ):
        raise ValueError("currency must be a three-letter uppercase code")
    tenant = connection.execute(
        "SELECT id FROM tenants WHERE id = %s FOR UPDATE",
        (tenant_id,),
    ).fetchone()
    if tenant is None:
        raise LookupError("tenant not found")
    account = connection.execute(
        """
        SELECT id, code, name, account_type, currency, is_active
          FROM chart_of_accounts
         WHERE tenant_id = %s AND id = %s
         FOR UPDATE
        """,
        (tenant_id, account_id),
    ).fetchone()
    if account is None:
        raise LookupError("retained-earnings account not found in the active tenant")
    if account[3] != "equity":
        raise ValueError("retained-earnings account must be an equity account")
    if account[4] != currency:
        raise ValueError("retained-earnings account currency must match the profile currency")
    if not account[5]:
        raise ValueError("retained-earnings account must be active")
    row = connection.execute(
        """
        INSERT INTO fiscal_period_closing_profiles (
            tenant_id, currency, retained_earnings_account_id, updated_by
        ) VALUES (%s, %s, %s, %s)
        ON CONFLICT (tenant_id, currency) DO UPDATE
            SET retained_earnings_account_id = EXCLUDED.retained_earnings_account_id,
                updated_by = EXCLUDED.updated_by,
                updated_at = clock_timestamp()
        RETURNING tenant_id, currency, retained_earnings_account_id, updated_by, updated_at
        """,
        (tenant_id, currency, account_id, updated_by),
    ).fetchone()
    return {
        "tenant_id": row[0],
        "currency": row[1],
        "retained_earnings_account_id": row[2],
        "updated_by": row[3],
        "updated_at": row[4],
        "account": {"id": account[0], "code": account[1], "name": account[2]},
    }


def list_fiscal_period_closing_profiles(
    connection: psycopg.Connection, *, tenant_id: str
) -> dict[str, list[dict[str, object]]]:
    tenant_id = _uuid(tenant_id)
    rows = connection.execute(
        """
        SELECT profile.currency, profile.retained_earnings_account_id,
               account.code, account.name, profile.updated_by, profile.updated_at
          FROM fiscal_period_closing_profiles profile
          JOIN chart_of_accounts account
            ON account.tenant_id = profile.tenant_id
           AND account.id = profile.retained_earnings_account_id
         WHERE profile.tenant_id = %s
         ORDER BY profile.currency
        """,
        (tenant_id,),
    ).fetchall()
    return {
        "items": [
            {
                "currency": row[0],
                "retained_earnings_account_id": row[1],
                "account_code": row[2],
                "account_name": row[3],
                "updated_by": row[4],
                "updated_at": row[5],
            }
            for row in rows
        ]
    }


def close_fiscal_period(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    closed_by: str,
    period_start: date,
    period_end: date,
    reason: str,
    close_income_statement: bool = False,
) -> dict[str, object]:
    """Close a tenant-local date range, optionally zeroing P&L into retained earnings."""
    tenant_id, closed_by = _uuid(tenant_id), _uuid(closed_by)
    if not isinstance(period_start, date) or not isinstance(period_end, date):
        raise TypeError("fiscal period boundaries must be dates")
    if period_start > period_end:
        raise ValueError("fiscal period start must not be after its end")
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
        raise ValueError("fiscal period close reason must contain 3 to 500 characters")
    if not isinstance(close_income_statement, bool):
        raise TypeError("close_income_statement must be a boolean")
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
            SELECT id, income_statement_closed
              FROM fiscal_period_closures
             WHERE tenant_id = %s AND period_start = %s AND period_end = %s
            """,
            (tenant_id, period_start, period_end),
        ).fetchone()
        if existing is not None:
            if existing[1] is not close_income_statement:
                raise ValueError(
                    "fiscal period was already closed with a different "
                    "income-statement closing setting"
                )
            result = get_fiscal_period_closure(
                connection, tenant_id=tenant_id, closure_id=str(existing[0])
            )
            result["created"] = False
            return result

        overlap = connection.execute(
            """
            SELECT 1 FROM fiscal_period_closures
             WHERE tenant_id = %s
               AND period_start <= %s
               AND period_end >= %s
             LIMIT 1
            """,
            (tenant_id, period_end, period_start),
        ).fetchone()
        if overlap is not None:
            raise ValueError("Fiscal-period closures cannot overlap")

        closure_id = str(uuid4())
        pending_entries: list[dict[str, object]] = []
        if close_income_statement:
            pnl_rows = connection.execute(
                """
                SELECT account.id, account.account_type, account.currency,
                       COALESCE(SUM(line.amount) FILTER (
                           WHERE line.side = 'debit'
                       ), 0) AS debit_total,
                       COALESCE(SUM(line.amount) FILTER (
                           WHERE line.side = 'credit'
                       ), 0) AS credit_total
                  FROM chart_of_accounts account
                  JOIN journal_lines line
                    ON line.tenant_id = account.tenant_id
                   AND line.account_id = account.id
                   AND line.currency = account.currency
                  JOIN journal_entries entry
                    ON entry.tenant_id = line.tenant_id
                   AND entry.id = line.journal_entry_id
                   AND entry.status IN ('posted', 'reversed')
                   AND entry.effective_at < (
                       (%s::date + 1)::timestamp AT TIME ZONE %s
                   )
                 WHERE account.tenant_id = %s
                   AND account.account_type IN ('revenue', 'expense')
                 GROUP BY account.id, account.account_type, account.currency
                HAVING COALESCE(SUM(line.amount) FILTER (
                           WHERE line.side = 'debit'
                       ), 0)
                    <> COALESCE(SUM(line.amount) FILTER (
                           WHERE line.side = 'credit'
                       ), 0)
                 ORDER BY account.currency, account.id
                """,
                (period_end, tenant_timezone, tenant_id),
            ).fetchall()
            by_currency: dict[str, list[tuple[object, str, Decimal, Decimal]]] = {}
            for account_id, account_type, currency, debits, credits in pnl_rows:
                by_currency.setdefault(currency, []).append(
                    (account_id, account_type, debits, credits)
                )
            for currency, rows in sorted(by_currency.items()):
                profile = connection.execute(
                    """
                    SELECT profile.retained_earnings_account_id
                      FROM fiscal_period_closing_profiles profile
                      JOIN chart_of_accounts account
                        ON account.tenant_id = profile.tenant_id
                       AND account.id = profile.retained_earnings_account_id
                     WHERE profile.tenant_id = %s
                       AND profile.currency = %s
                       AND account.account_type = 'equity'
                       AND account.currency = profile.currency
                       AND account.is_active
                     FOR UPDATE OF profile, account
                    """,
                    (tenant_id, currency),
                ).fetchone()
                if profile is None:
                    raise ValueError(
                        f"configure an active retained-earnings equity account for {currency} "
                        "before closing income and expenses"
                    )
                retained_account_id = str(profile[0])
                lines, net_income = _closing_journal_lines(
                    rows, retained_earnings_account_id=retained_account_id
                )
                if not lines:
                    continue
                if len(lines) > 32767:
                    raise ValueError("closing journal exceeds the supported line count")
                journal_id = str(uuid4())
                reference = f"FISCAL-CLOSE-{closure_id}-{currency}"
                effective_at = connection.execute(
                    """
                    SELECT ((%s::date + 1)::timestamp AT TIME ZONE %s)
                           - INTERVAL '1 microsecond'
                    """,
                    (period_end, tenant_timezone),
                ).fetchone()[0]
                connection.execute(
                    """
                    INSERT INTO journal_entries (
                        id, tenant_id, reference, description, effective_at
                    ) VALUES (%s, %s, %s, %s, %s)
                    """,
                    (
                        journal_id, tenant_id, reference,
                        (
                            f"Fiscal-period revenue and expense close "
                            f"{period_start} to {period_end} ({currency})"
                        ),
                        effective_at,
                    ),
                )
                for line_number, (account_id, side, amount) in enumerate(lines, start=1):
                    connection.execute(
                        """
                        INSERT INTO journal_lines (
                            id, tenant_id, journal_entry_id, account_id,
                            line_number, side, amount, currency, memo
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            str(uuid4()), tenant_id, journal_id, account_id,
                            line_number, side, amount, currency,
                            "Fiscal-period closing entry",
                        ),
                    )
                connection.execute(
                    "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
                    (tenant_id, journal_id),
                )
                pending_entries.append(
                    {
                        "currency": currency,
                        "journal_entry_id": journal_id,
                        "retained_earnings_account_id": retained_account_id,
                        "net_income": net_income,
                    }
                )

        try:
            connection.execute(
                """
                INSERT INTO fiscal_period_closures (
                    id, tenant_id, period_start, period_end,
                    timezone_snapshot, close_reason, closed_by,
                    income_statement_closed
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    closure_id, tenant_id, period_start, period_end,
                    tenant_timezone, reason, closed_by, close_income_statement,
                ),
            )
        except psycopg.errors.RaiseException as exc:
            raise ValueError(str(exc).splitlines()[0]) from exc

        for entry in pending_entries:
            connection.execute(
                """
                INSERT INTO fiscal_period_closing_entries (
                    tenant_id, closure_id, currency, journal_entry_id,
                    retained_earnings_account_id, net_income
                ) VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    tenant_id, closure_id, entry["currency"],
                    entry["journal_entry_id"], entry["retained_earnings_account_id"],
                    entry["net_income"],
                ),
            )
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
               close_reason, closed_by, closed_at, income_statement_closed
          FROM fiscal_period_closures
         WHERE tenant_id = %s AND id = %s
        """,
        (_uuid(tenant_id), _uuid(closure_id)),
    ).fetchone()
    if row is None:
        raise LookupError("fiscal-period closure not found in the active tenant")
    keys = (
        "id", "period_start", "period_end", "timezone",
        "close_reason", "closed_by", "closed_at", "income_statement_closed",
    )
    result = dict(zip(keys, row, strict=True))
    closing_rows = connection.execute(
        """
        SELECT currency, journal_entry_id, retained_earnings_account_id, net_income
          FROM fiscal_period_closing_entries
         WHERE tenant_id = %s AND closure_id = %s
         ORDER BY currency
        """,
        (_uuid(tenant_id), _uuid(closure_id)),
    ).fetchall()
    result["closing_entries"] = [
        {
            "currency": item[0],
            "journal_entry_id": item[1],
            "retained_earnings_account_id": item[2],
            "net_income": item[3],
        }
        for item in closing_rows
    ]
    return result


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
        SELECT closure.id, closure.period_start, closure.period_end,
               closure.timezone_snapshot, closure.close_reason,
               closure.closed_by, closure.closed_at,
               closure.income_statement_closed,
               (SELECT COUNT(*) FROM fiscal_period_closing_entries closing
                 WHERE closing.tenant_id = closure.tenant_id
                   AND closing.closure_id = closure.id) AS closing_entry_count
          FROM fiscal_period_closures closure
         WHERE closure.tenant_id = %s
         ORDER BY closure.period_start DESC, closure.period_end DESC, closure.id DESC
         LIMIT %s OFFSET %s
        """,
        (tenant_id, limit, offset),
    ).fetchall()
    keys = (
        "id", "period_start", "period_end", "timezone",
        "close_reason", "closed_by", "closed_at",
        "income_statement_closed", "closing_entry_count",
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
        raise TypeError("trial-balance as-of value must be a date")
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
