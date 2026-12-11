"""Read-only tenant-scoped accounting reports over immutable journal history."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID

import psycopg

_ZERO = Decimal("0.0000")
_MAX_PAGE_SIZE = 500
_MAX_OFFSET = 1_000_000


def _tenant_uuid(value: str) -> str:
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("tenant_id must be a UUID") from exc


def _date_range(date_from: date, date_to: date) -> None:
    if not isinstance(date_from, date) or not isinstance(date_to, date):
        raise TypeError("report dates must be calendar dates")
    if date_from > date_to:
        raise ValueError("date_from must not be after date_to")


def _pagination(limit: int, offset: int) -> None:
    if not 1 <= limit <= _MAX_PAGE_SIZE:
        raise ValueError("limit must be between 1 and 500")
    if not 0 <= offset <= _MAX_OFFSET:
        raise ValueError("offset is outside the supported range")


def _tenant_timezone(connection: psycopg.Connection, tenant_id: str) -> str:
    row = connection.execute(
        "SELECT timezone FROM tenants WHERE id = %s",
        (tenant_id,),
    ).fetchone()
    if row is None:
        raise LookupError("tenant not found")
    return row[0]


def get_trial_balance(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    as_of: date,
) -> dict[str, object]:
    tenant_id = _tenant_uuid(tenant_id)
    if not isinstance(as_of, date):
        raise TypeError("as_of must be a calendar date")
    timezone = _tenant_timezone(connection, tenant_id)
    rows = connection.execute(
        """
        SELECT account.id, account.code, account.name, account.account_type,
               account.currency, account.is_active,
               COALESCE(
                   SUM(line.amount) FILTER (
                       WHERE entry.id IS NOT NULL AND line.side = 'debit'
                   ), 0
               ) AS debits,
               COALESCE(
                   SUM(line.amount) FILTER (
                       WHERE entry.id IS NOT NULL AND line.side = 'credit'
                   ), 0
               ) AS credits
          FROM chart_of_accounts account
          LEFT JOIN journal_lines line
            ON line.tenant_id = account.tenant_id
           AND line.account_id = account.id
          LEFT JOIN journal_entries entry
            ON entry.tenant_id = line.tenant_id
           AND entry.id = line.journal_entry_id
           AND entry.status IN ('posted', 'reversed')
           AND entry.effective_at < ((%s::date + 1)::timestamp AT TIME ZONE %s)
         WHERE account.tenant_id = %s
         GROUP BY account.id, account.code, account.name, account.account_type,
                  account.currency, account.is_active
         ORDER BY account.currency, account.code, account.id
        """,
        (as_of, timezone, tenant_id),
    ).fetchall()
    accounts: list[dict[str, object]] = []
    totals: dict[str, dict[str, Decimal]] = {}
    for row in rows:
        account_id, code, name, account_type, currency, active, debits, credits = row
        # A missing journal entry is excluded even though the account is retained.
        # The aggregate above uses a left join, so drafts never contribute.
        debits = debits or _ZERO
        credits = credits or _ZERO
        balance = (
            debits - credits
            if account_type in {"asset", "expense"}
            else credits - debits
        )
        accounts.append(
            {
                "account_id": account_id,
                "code": code,
                "name": name,
                "account_type": account_type,
                "currency": currency,
                "is_active": active,
                "debit_total": debits,
                "credit_total": credits,
                "normal_balance": balance,
            }
        )
        bucket = totals.setdefault(
            currency, {"debit_total": _ZERO, "credit_total": _ZERO}
        )
        bucket["debit_total"] += debits
        bucket["credit_total"] += credits
    return {
        "as_of": as_of,
        "timezone": timezone,
        "accounts": accounts,
        "currency_totals": [
            {
                "currency": currency,
                "debit_total": values["debit_total"],
                "credit_total": values["credit_total"],
                "difference": values["debit_total"] - values["credit_total"],
            }
            for currency, values in sorted(totals.items())
        ],
    }


def get_income_statement(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    date_from: date,
    date_to: date,
) -> dict[str, object]:
    tenant_id = _tenant_uuid(tenant_id)
    _date_range(date_from, date_to)
    timezone = _tenant_timezone(connection, tenant_id)
    rows = connection.execute(
        """
        SELECT account.id, account.code, account.name, account.account_type,
               account.currency,
               COALESCE(SUM(line.amount) FILTER (WHERE line.side = 'debit'), 0) AS debits,
               COALESCE(SUM(line.amount) FILTER (WHERE line.side = 'credit'), 0) AS credits
          FROM chart_of_accounts account
          JOIN journal_lines line
            ON line.tenant_id = account.tenant_id AND line.account_id = account.id
          JOIN journal_entries entry
            ON entry.tenant_id = line.tenant_id AND entry.id = line.journal_entry_id
           AND entry.status IN ('posted', 'reversed')
           AND entry.effective_at >= (%s::date::timestamp AT TIME ZONE %s)
           AND entry.effective_at < ((%s::date + 1)::timestamp AT TIME ZONE %s)
           AND NOT EXISTS (
               SELECT 1
                 FROM fiscal_period_closing_entries closing
                WHERE closing.tenant_id = entry.tenant_id
                  AND (
                      closing.journal_entry_id = entry.id
                      OR closing.journal_entry_id = entry.reversal_of
                  )
           )
         WHERE account.tenant_id = %s
           AND account.account_type IN ('revenue', 'expense')
         GROUP BY account.id, account.code, account.name, account.account_type,
                  account.currency
         ORDER BY account.currency, account.account_type, account.code, account.id
        """,
        (date_from, timezone, date_to, timezone, tenant_id),
    ).fetchall()
    details: list[dict[str, object]] = []
    totals: dict[str, dict[str, Decimal]] = {}
    for row in rows:
        account_id, code, name, account_type, currency, debits, credits = row
        debits = debits or _ZERO
        credits = credits or _ZERO
        amount = credits - debits if account_type == "revenue" else debits - credits
        details.append(
            {
                "account_id": account_id,
                "code": code,
                "name": name,
                "account_type": account_type,
                "currency": currency,
                "debit_total": debits,
                "credit_total": credits,
                "reported_amount": amount,
            }
        )
        bucket = totals.setdefault(
            currency, {"revenue": _ZERO, "expense": _ZERO}
        )
        bucket[account_type] += amount
    return {
        "date_from": date_from,
        "date_to": date_to,
        "timezone": timezone,
        "accounts": details,
        "currency_totals": [
            {
                "currency": currency,
                "revenue": values["revenue"],
                "expense": values["expense"],
                "net_income": values["revenue"] - values["expense"],
            }
            for currency, values in sorted(totals.items())
        ],
    }


def get_general_ledger(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    account_id: str,
    date_from: date,
    date_to: date,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, object]:
    tenant_id = _tenant_uuid(tenant_id)
    try:
        account_id = str(UUID(account_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("account_id must be a UUID") from exc
    _date_range(date_from, date_to)
    _pagination(limit, offset)
    timezone = _tenant_timezone(connection, tenant_id)
    account = connection.execute(
        """
        SELECT id, code, name, account_type, currency
          FROM chart_of_accounts
         WHERE tenant_id = %s AND id = %s
        """,
        (tenant_id, account_id),
    ).fetchone()
    if account is None:
        raise LookupError("account not found in the active tenant")
    account_id, code, name, account_type, currency = account
    normal_side = "debit" if account_type in {"asset", "expense"} else "credit"
    opening = connection.execute(
        """
        SELECT COALESCE(SUM(
            CASE WHEN line.side = %s THEN line.amount ELSE -line.amount END
        ), 0)
          FROM journal_lines line
          JOIN journal_entries entry
            ON entry.tenant_id = line.tenant_id AND entry.id = line.journal_entry_id
         WHERE line.tenant_id = %s AND line.account_id = %s
           AND entry.status IN ('posted', 'reversed')
           AND entry.effective_at < (%s::date::timestamp AT TIME ZONE %s)
        """,
        (normal_side, tenant_id, account_id, date_from, timezone),
    ).fetchone()[0] or _ZERO
    total = connection.execute(
        """
        SELECT COUNT(*)
          FROM journal_lines line
          JOIN journal_entries entry
            ON entry.tenant_id = line.tenant_id AND entry.id = line.journal_entry_id
         WHERE line.tenant_id = %s AND line.account_id = %s
           AND entry.status IN ('posted', 'reversed')
           AND entry.effective_at >= (%s::date::timestamp AT TIME ZONE %s)
           AND entry.effective_at < ((%s::date + 1)::timestamp AT TIME ZONE %s)
        """,
        (tenant_id, account_id, date_from, timezone, date_to, timezone),
    ).fetchone()[0]
    rows = connection.execute(
        """
        WITH opening AS (
            SELECT COALESCE(SUM(
                CASE WHEN line.side = %s THEN line.amount ELSE -line.amount END
            ), 0) AS balance
              FROM journal_lines line
              JOIN journal_entries entry
                ON entry.tenant_id = line.tenant_id AND entry.id = line.journal_entry_id
             WHERE line.tenant_id = %s AND line.account_id = %s
               AND entry.status IN ('posted', 'reversed')
               AND entry.effective_at < (%s::date::timestamp AT TIME ZONE %s)
        ),
        activity AS (
            SELECT entry.id AS journal_entry_id, entry.reference,
                   entry.description, entry.effective_at, line.id AS journal_line_id,
                   line.line_number, line.side, line.amount, line.memo,
                   SUM(CASE WHEN line.side = %s THEN line.amount ELSE -line.amount END)
                       OVER (ORDER BY entry.effective_at, entry.id, line.line_number
                             ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
                       + (SELECT balance FROM opening) AS running_balance
              FROM journal_lines line
              JOIN journal_entries entry
                ON entry.tenant_id = line.tenant_id AND entry.id = line.journal_entry_id
             WHERE line.tenant_id = %s AND line.account_id = %s
               AND entry.status IN ('posted', 'reversed')
               AND entry.effective_at >= (%s::date::timestamp AT TIME ZONE %s)
               AND entry.effective_at < ((%s::date + 1)::timestamp AT TIME ZONE %s)
        )
        SELECT journal_entry_id, reference, description, effective_at,
               journal_line_id, line_number, side, amount, memo, running_balance
          FROM activity
         ORDER BY effective_at, journal_entry_id, line_number
         LIMIT %s OFFSET %s
        """,
        (
            normal_side, tenant_id, account_id, date_from, timezone,
            normal_side, tenant_id, account_id, date_from, timezone, date_to, timezone,
            limit, offset,
        ),
    ).fetchall()
    items = [
        {
            "journal_entry_id": row[0],
            "reference": row[1],
            "description": row[2],
            "effective_at": row[3],
            "journal_line_id": row[4],
            "line_number": row[5],
            "side": row[6],
            "amount": row[7],
            "memo": row[8],
            "running_balance": row[9],
        }
        for row in rows
    ]
    closing = opening
    if total:
        # The final running balance is computed with the same complete ordered set,
        # not from the paginated page, so later pages share the same closing balance.
        closing = connection.execute(
            """
            SELECT COALESCE(SUM(
                CASE WHEN line.side = %s THEN line.amount ELSE -line.amount END
            ), 0) + %s
              FROM journal_lines line
              JOIN journal_entries entry
                ON entry.tenant_id = line.tenant_id AND entry.id = line.journal_entry_id
             WHERE line.tenant_id = %s AND line.account_id = %s
               AND entry.status IN ('posted', 'reversed')
               AND entry.effective_at >= (%s::date::timestamp AT TIME ZONE %s)
               AND entry.effective_at < ((%s::date + 1)::timestamp AT TIME ZONE %s)
            """,
            (normal_side, opening, tenant_id, account_id, date_from, timezone, date_to, timezone),
        ).fetchone()[0]
    return {
        "account": {
            "account_id": account_id,
            "code": code,
            "name": name,
            "account_type": account_type,
            "currency": currency,
        },
        "date_from": date_from,
        "date_to": date_to,
        "timezone": timezone,
        "opening_balance": opening,
        "closing_balance": closing,
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def get_balance_sheet(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    as_of: date,
) -> dict[str, object]:
    tenant_id = _tenant_uuid(tenant_id)
    if not isinstance(as_of, date):
        raise TypeError("as_of must be a calendar date")
    timezone = _tenant_timezone(connection, tenant_id)
    rows = connection.execute(
        """
        SELECT account.id, account.code, account.name, account.account_type,
               account.currency, account.is_active,
               COALESCE(
                   SUM(line.amount) FILTER (
                       WHERE entry.id IS NOT NULL AND line.side = 'debit'
                   ), 0
               ) AS debits,
               COALESCE(
                   SUM(line.amount) FILTER (
                       WHERE entry.id IS NOT NULL AND line.side = 'credit'
                   ), 0
               ) AS credits
          FROM chart_of_accounts account
          LEFT JOIN journal_lines line
            ON line.tenant_id = account.tenant_id
           AND line.account_id = account.id
          LEFT JOIN journal_entries entry
            ON entry.tenant_id = line.tenant_id
           AND entry.id = line.journal_entry_id
           AND entry.status IN ('posted', 'reversed')
           AND entry.effective_at < ((%s::date + 1)::timestamp AT TIME ZONE %s)
         WHERE account.tenant_id = %s
         GROUP BY account.id, account.code, account.name, account.account_type,
                  account.currency, account.is_active
         ORDER BY account.currency, account.account_type, account.code, account.id
        """,
        (as_of, timezone, tenant_id),
    ).fetchall()
    sections: dict[str, list[dict[str, object]]] = {
        "assets": [],
        "liabilities": [],
        "equity_accounts": [],
    }
    totals: dict[str, dict[str, Decimal]] = {}
    for row in rows:
        account_id, code, name, account_type, currency, active, debits, credits = row
        debits = debits or _ZERO
        credits = credits or _ZERO
        if account_type in {"asset", "expense"}:
            normal_balance = debits - credits
        else:
            normal_balance = credits - debits
        bucket = totals.setdefault(
            currency,
            {
                "assets": _ZERO,
                "liabilities": _ZERO,
                "equity_accounts": _ZERO,
                "revenue": _ZERO,
                "expenses": _ZERO,
            },
        )
        if account_type == "asset":
            bucket["assets"] += normal_balance
            section = "assets"
        elif account_type == "liability":
            bucket["liabilities"] += normal_balance
            section = "liabilities"
        elif account_type == "equity":
            bucket["equity_accounts"] += normal_balance
            section = "equity_accounts"
        elif account_type == "revenue":
            bucket["revenue"] += normal_balance
            section = None
        else:
            bucket["expenses"] += normal_balance
            section = None
        if section is not None:
            sections[section].append(
                {
                    "account_id": account_id,
                    "code": code,
                    "name": name,
                    "currency": currency,
                    "is_active": active,
                    "debit_total": debits,
                    "credit_total": credits,
                    "normal_balance": normal_balance,
                }
            )
    currency_totals = []
    for currency, values in sorted(totals.items()):
        accumulated_earnings = values["revenue"] - values["expenses"]
        total_equity = values["equity_accounts"] + accumulated_earnings
        total_liabilities_and_equity = values["liabilities"] + total_equity
        difference = values["assets"] - total_liabilities_and_equity
        currency_totals.append(
            {
                "currency": currency,
                "assets": values["assets"],
                "liabilities": values["liabilities"],
                "equity_accounts": values["equity_accounts"],
                "unclosed_accumulated_earnings": accumulated_earnings,
                "total_equity": total_equity,
                "total_liabilities_and_equity": total_liabilities_and_equity,
                "balance_difference": difference,
                "is_balanced": difference == _ZERO,
            }
        )
    return {
        "as_of": as_of,
        "timezone": timezone,
        "assets": sections["assets"],
        "liabilities": sections["liabilities"],
        "equity_accounts": sections["equity_accounts"],
        "currency_totals": currency_totals,
        "earnings_basis": "cumulative_unclosed_revenue_less_expenses",
        "is_balanced": all(item["is_balanced"] for item in currency_totals),
    }



def _cash_flow_activity(
    cash_delta: Decimal,
    operating_delta: Decimal,
    investing_delta: Decimal,
    financing_delta: Decimal,
) -> dict[str, Decimal]:
    operating = -operating_delta
    investing = -investing_delta
    financing = -financing_delta
    unclassified = cash_delta - operating - investing - financing
    return {
        "operating_cash_flow": operating,
        "investing_cash_flow": investing,
        "financing_cash_flow": financing,
        "unclassified_cash_flow": unclassified,
    }


def get_cash_flow_statement(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    date_from: date,
    date_to: date,
) -> dict[str, object]:
    """Return a currency-separated direct-method cash-flow statement."""
    tenant_id = _tenant_uuid(tenant_id)
    _date_range(date_from, date_to)
    timezone = _tenant_timezone(connection, tenant_id)
    future_cash_accounts = connection.execute(
        """
        SELECT COUNT(*)
          FROM cash_flow_account_profiles
         WHERE tenant_id = %s
           AND classification = 'cash_equivalent'
           AND effective_from > %s
           AND effective_from <= %s
        """,
        (tenant_id, date_from, date_to),
    ).fetchone()[0]
    if future_cash_accounts:
        raise ValueError(
            "cash-equivalent accounts must be effective on or before date_from "
            "for the full report range"
        )
    cash_accounts = connection.execute(
        """
        SELECT account.id, account.code, account.name, account.currency
          FROM cash_flow_account_profiles profile
          JOIN chart_of_accounts account
            ON account.tenant_id = profile.tenant_id
           AND account.id = profile.account_id
         WHERE profile.tenant_id = %s
           AND profile.classification = 'cash_equivalent'
           AND profile.effective_from <= %s
           AND (profile.effective_to IS NULL OR profile.effective_to > %s)
         ORDER BY account.currency, account.code, account.id
        """,
        (tenant_id, date_from, date_from),
    ).fetchall()
    if not cash_accounts:
        raise ValueError(
            "configure at least one cash-equivalent account effective on date_from"
        )
    cash_account_items = [
        {
            "account_id": row[0],
            "code": row[1],
            "name": row[2],
            "currency": row[3],
        }
        for row in cash_accounts
    ]
    currencies = sorted({row[3] for row in cash_accounts})

    opening_rows = connection.execute(
        """
        WITH cash_accounts AS (
            SELECT account.id, account.currency
              FROM cash_flow_account_profiles profile
              JOIN chart_of_accounts account
                ON account.tenant_id = profile.tenant_id
               AND account.id = profile.account_id
             WHERE profile.tenant_id = %s
               AND profile.classification = 'cash_equivalent'
               AND profile.effective_from <= %s
               AND (profile.effective_to IS NULL OR profile.effective_to > %s)
        )
        SELECT cash_accounts.currency,
               COALESCE(SUM(
                   CASE WHEN entry.id IS NOT NULL THEN
                       CASE WHEN line.side = 'debit'
                            THEN line.amount ELSE -line.amount END
                   ELSE 0 END
               ), 0)
          FROM cash_accounts
          LEFT JOIN journal_lines line
            ON line.tenant_id = %s AND line.account_id = cash_accounts.id
          LEFT JOIN journal_entries entry
            ON entry.tenant_id = line.tenant_id
           AND entry.id = line.journal_entry_id
           AND entry.status IN ('posted', 'reversed')
           AND entry.effective_at < ((%s::date)::timestamp AT TIME ZONE %s)
         GROUP BY cash_accounts.currency
        """,
        (tenant_id, date_from, date_from, tenant_id, date_from, timezone),
    ).fetchall()
    opening = {row[0]: row[1] or _ZERO for row in opening_rows}

    closing_rows = connection.execute(
        """
        WITH cash_accounts AS (
            SELECT account.id, account.currency
              FROM cash_flow_account_profiles profile
              JOIN chart_of_accounts account
                ON account.tenant_id = profile.tenant_id
               AND account.id = profile.account_id
             WHERE profile.tenant_id = %s
               AND profile.classification = 'cash_equivalent'
               AND profile.effective_from <= %s
               AND (profile.effective_to IS NULL OR profile.effective_to > %s)
        )
        SELECT cash_accounts.currency,
               COALESCE(SUM(
                   CASE WHEN entry.id IS NOT NULL THEN
                       CASE WHEN line.side = 'debit'
                            THEN line.amount ELSE -line.amount END
                   ELSE 0 END
               ), 0)
          FROM cash_accounts
          LEFT JOIN journal_lines line
            ON line.tenant_id = %s AND line.account_id = cash_accounts.id
          LEFT JOIN journal_entries entry
            ON entry.tenant_id = line.tenant_id
           AND entry.id = line.journal_entry_id
           AND entry.status IN ('posted', 'reversed')
           AND entry.effective_at < ((%s::date + 1)::timestamp AT TIME ZONE %s)
         GROUP BY cash_accounts.currency
        """,
        (tenant_id, date_from, date_from, tenant_id, date_to, timezone),
    ).fetchall()
    ledger_closing = {row[0]: row[1] or _ZERO for row in closing_rows}

    activity_rows = connection.execute(
        """
        WITH per_entry AS (
            SELECT entry.id, line.currency,
                   COALESCE(SUM(
                       CASE WHEN profile.classification = 'cash_equivalent'
                            THEN CASE WHEN line.side = 'debit'
                                      THEN line.amount ELSE -line.amount END
                            ELSE 0 END
                   ), 0) AS cash_delta,
                   COALESCE(SUM(
                       CASE WHEN profile.classification = 'operating'
                            THEN CASE WHEN line.side = 'debit'
                                      THEN line.amount ELSE -line.amount END
                            ELSE 0 END
                   ), 0) AS operating_delta,
                   COALESCE(SUM(
                       CASE WHEN profile.classification = 'investing'
                            THEN CASE WHEN line.side = 'debit'
                                      THEN line.amount ELSE -line.amount END
                            ELSE 0 END
                   ), 0) AS investing_delta,
                   COALESCE(SUM(
                       CASE WHEN profile.classification = 'financing'
                            THEN CASE WHEN line.side = 'debit'
                                      THEN line.amount ELSE -line.amount END
                            ELSE 0 END
                   ), 0) AS financing_delta
              FROM journal_entries entry
              JOIN journal_lines line
                ON line.tenant_id = entry.tenant_id
               AND line.journal_entry_id = entry.id
              LEFT JOIN cash_flow_account_profiles profile
                ON profile.tenant_id = line.tenant_id
               AND profile.account_id = line.account_id
               AND (entry.effective_at AT TIME ZONE %s)::date >= profile.effective_from
               AND (
                   profile.effective_to IS NULL
                   OR (entry.effective_at AT TIME ZONE %s)::date < profile.effective_to
               )
             WHERE entry.tenant_id = %s
               AND entry.status IN ('posted', 'reversed')
               AND entry.effective_at >= ((%s::date)::timestamp AT TIME ZONE %s)
               AND entry.effective_at < ((%s::date + 1)::timestamp AT TIME ZONE %s)
             GROUP BY entry.id, line.currency
        )
        SELECT currency,
               SUM(cash_delta) AS net_change_in_cash,
               SUM(operating_delta) AS operating_delta,
               SUM(investing_delta) AS investing_delta,
               SUM(financing_delta) AS financing_delta,
               SUM(ABS(
                   cash_delta + operating_delta + investing_delta + financing_delta
               )) AS unclassified_cash_movement
          FROM per_entry
         WHERE cash_delta <> 0
         GROUP BY currency
        """,
        (timezone, timezone, tenant_id, date_from, timezone, date_to, timezone),
    ).fetchall()
    activity = {
        row[0]: {
            "net_change_in_cash": row[1] or _ZERO,
            **_cash_flow_activity(
                row[1] or _ZERO,
                row[2] or _ZERO,
                row[3] or _ZERO,
                row[4] or _ZERO,
            ),
            "unclassified_cash_movement": row[5] or _ZERO,
        }
        for row in activity_rows
    }

    currency_totals = []
    for currency in currencies:
        opening_cash = opening.get(currency, _ZERO)
        closing_cash = ledger_closing.get(currency, _ZERO)
        flows = activity.get(currency, {})
        net_change = flows.get("net_change_in_cash", _ZERO)
        reconciliation_difference = opening_cash + net_change - closing_cash
        unclassified = flows.get("unclassified_cash_flow", _ZERO)
        unclassified_movement = flows.get("unclassified_cash_movement", _ZERO)
        currency_totals.append(
            {
                "currency": currency,
                "opening_cash": opening_cash,
                "operating_cash_flow": flows.get("operating_cash_flow", _ZERO),
                "investing_cash_flow": flows.get("investing_cash_flow", _ZERO),
                "financing_cash_flow": flows.get("financing_cash_flow", _ZERO),
                "unclassified_cash_flow": unclassified,
                "unclassified_cash_movement": unclassified_movement,
                "net_change_in_cash": net_change,
                "closing_cash": opening_cash + net_change,
                "ledger_closing_cash": closing_cash,
                "reconciliation_difference": reconciliation_difference,
                "is_reconciled": reconciliation_difference == _ZERO,
                "classification_complete": unclassified_movement == _ZERO,
            }
        )
    return {
        "method": "direct",
        "date_from": date_from,
        "date_to": date_to,
        "timezone": timezone,
        "cash_accounts": cash_account_items,
        "currency_totals": currency_totals,
        "is_reconciled": all(item["is_reconciled"] for item in currency_totals),
        "classification_complete": all(
            item["classification_complete"] for item in currency_totals
        ),
    }




def _journal_filters(
    *,
    date_from: date | None,
    date_to: date | None,
    status: str | None,
    currency: str | None,
    reference: str | None,
) -> None:
    if (date_from is None) != (date_to is None):
        raise ValueError("date_from and date_to must be provided together")
    if date_from is not None and date_to is not None:
        _date_range(date_from, date_to)
    if status is not None and status not in {"posted", "reversed"}:
        raise ValueError("status must be posted or reversed")
    if currency is not None and (
        not isinstance(currency, str)
        or len(currency) != 3
        or not currency.isalpha()
        or currency.upper() != currency
    ):
        raise ValueError("currency must be a three-letter uppercase code")
    if reference is not None and (
        not isinstance(reference, str) or not 1 <= len(reference.strip()) <= 96
    ):
        raise ValueError("reference search must contain 1 to 96 characters")


def get_journal_entries(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    date_from: date | None = None,
    date_to: date | None = None,
    status: str | None = None,
    currency: str | None = None,
    reference: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, object]:
    """List posted/reversed tenant journals with bounded filters and pagination."""
    tenant_id = _tenant_uuid(tenant_id)
    _pagination(limit, offset)
    _journal_filters(
        date_from=date_from,
        date_to=date_to,
        status=status,
        currency=currency,
        reference=reference,
    )
    timezone = _tenant_timezone(connection, tenant_id)
    clauses = ["entry.tenant_id = %s", "entry.status IN ('posted', 'reversed')"]
    params: list[object] = [tenant_id]
    if date_from is not None and date_to is not None:
        clauses.extend([
            "entry.effective_at >= ((%s::date)::timestamp AT TIME ZONE %s)",
            "entry.effective_at < ((%s::date + 1)::timestamp AT TIME ZONE %s)",
        ])
        params.extend([date_from, timezone, date_to, timezone])
    if status is not None:
        clauses.append("entry.status = %s")
        params.append(status)
    if currency is not None:
        clauses.append(
            "EXISTS (SELECT 1 FROM journal_lines filter_line "
            "WHERE filter_line.tenant_id = entry.tenant_id "
            "AND filter_line.journal_entry_id = entry.id "
            "AND filter_line.currency = %s)"
        )
        params.append(currency)
    if reference is not None:
        clauses.append("entry.reference ILIKE %s")
        params.append(f"%{reference.strip()}%")
    where = " AND ".join(clauses)
    total = connection.execute(
        f"SELECT COUNT(*) FROM journal_entries entry WHERE {where}",
        params,
    ).fetchone()[0]
    rows = connection.execute(
        f"""
        SELECT entry.id, entry.reference, entry.description,
               entry.effective_at, entry.created_at, entry.status,
               entry.reversal_of, MIN(line.currency) AS currency,
               COALESCE(SUM(line.amount) FILTER (WHERE line.side = 'debit'), 0)
                   AS debit_total,
               COALESCE(SUM(line.amount) FILTER (WHERE line.side = 'credit'), 0)
                   AS credit_total,
               COUNT(line.id) AS line_count
          FROM journal_entries entry
          JOIN journal_lines line
            ON line.tenant_id = entry.tenant_id
           AND line.journal_entry_id = entry.id
         WHERE {where}
         GROUP BY entry.tenant_id, entry.id, entry.reference, entry.description,
                  entry.effective_at, entry.created_at, entry.status, entry.reversal_of
         ORDER BY entry.effective_at DESC, entry.created_at DESC, entry.id DESC
         LIMIT %s OFFSET %s
        """,
        [*params, limit, offset],
    ).fetchall()
    keys = (
        "journal_id", "reference", "description", "effective_at", "created_at",
        "status", "reversal_of", "currency", "debit_total", "credit_total",
        "line_count",
    )
    return {
        "items": [dict(zip(keys, row, strict=True)) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
        "filters": {
            "date_from": date_from,
            "date_to": date_to,
            "status": status,
            "currency": currency,
            "reference": reference.strip() if reference is not None else None,
            "timezone": timezone,
        },
    }


def get_journal_entry(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    journal_id: str,
) -> dict[str, object]:
    """Return one posted/reversed journal and its immutable account-line detail."""
    tenant_id = _tenant_uuid(tenant_id)
    try:
        journal_id = str(UUID(journal_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("journal_id must be a UUID") from exc
    header = connection.execute(
        """
        SELECT entry.id, entry.reference, entry.description,
               entry.effective_at, entry.created_at, entry.status,
               entry.reversal_of
          FROM journal_entries entry
         WHERE entry.tenant_id = %s
           AND entry.id = %s
           AND entry.status IN ('posted', 'reversed')
        """,
        (tenant_id, journal_id),
    ).fetchone()
    if header is None:
        raise LookupError("journal not found in the active tenant")
    rows = connection.execute(
        """
        SELECT line.id, line.line_number, line.side, line.amount,
               line.currency, line.memo, account.id, account.code,
               account.name, account.account_type
          FROM journal_lines line
          JOIN chart_of_accounts account
            ON account.tenant_id = line.tenant_id
           AND account.id = line.account_id
         WHERE line.tenant_id = %s AND line.journal_entry_id = %s
         ORDER BY line.line_number, line.id
        """,
        (tenant_id, journal_id),
    ).fetchall()
    line_keys = (
        "line_id", "line_number", "side", "amount", "currency", "memo",
        "account_id", "account_code", "account_name", "account_type",
    )
    lines = [dict(zip(line_keys, row, strict=True)) for row in rows]
    debit_total = sum(
        (line["amount"] for line in lines if line["side"] == "debit"), _ZERO
    )
    credit_total = sum(
        (line["amount"] for line in lines if line["side"] == "credit"), _ZERO
    )
    return {
        "journal_id": header[0],
        "reference": header[1],
        "description": header[2],
        "effective_at": header[3],
        "created_at": header[4],
        "status": header[5],
        "reversal_of": header[6],
        "lines": lines,
        "debit_total": debit_total,
        "credit_total": credit_total,
        "is_balanced": debit_total == credit_total and bool(lines),
    }


def _ar_aging_bucket(as_of: date, due_date: date) -> tuple[int, str]:
    """Return overdue days and the corresponding receivable aging bucket."""
    days_overdue = max((as_of - due_date).days, 0)
    if days_overdue == 0:
        return days_overdue, "current"
    if days_overdue <= 30:
        return days_overdue, "days_1_30"
    if days_overdue <= 60:
        return days_overdue, "days_31_60"
    if days_overdue <= 90:
        return days_overdue, "days_61_90"
    return days_overdue, "days_91_plus"


def get_ar_aging_report(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    as_of: date,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, object]:
    """Return issued-invoice receivables outstanding as of a tenant-local date."""
    tenant_id = _tenant_uuid(tenant_id)
    if not isinstance(as_of, date):
        raise TypeError("as_of must be a calendar date")
    _pagination(limit, offset)
    timezone = _tenant_timezone(connection, tenant_id)

    balances = """
        WITH bounds AS (
            SELECT %s::date AS as_of,
                   ((%s::date + 1)::timestamp AT TIME ZONE %s) AS cutoff
        ),
        invoice_balances AS (
            SELECT invoice.id, invoice.subscriber_id, invoice.invoice_number,
                   invoice.customer_name_snapshot, invoice.customer_username_snapshot,
                   invoice.issue_date, invoice.due_date, invoice.currency,
                   invoice.total AS invoice_total,
                   COALESCE(debits.amount, 0) AS debited_amount,
                   COALESCE(allocations.amount, 0) AS allocated_amount,
                   COALESCE(reversals.amount, 0) AS reversed_allocation_amount,
                   COALESCE(credits.amount, 0) AS credited_amount,
                   invoice.total
                       + COALESCE(debits.amount, 0)
                       - COALESCE(allocations.amount, 0)
                       + COALESCE(reversals.amount, 0)
                       - COALESCE(credits.amount, 0) AS outstanding_amount,
                   bounds.as_of
              FROM invoices invoice
              CROSS JOIN bounds
              LEFT JOIN LATERAL (
                  SELECT SUM(note.amount) AS amount
                    FROM debit_notes note
                   WHERE note.tenant_id = invoice.tenant_id
                     AND note.invoice_id = invoice.id
                     AND note.issued_at < bounds.cutoff
              ) debits ON TRUE
              LEFT JOIN LATERAL (
                  SELECT SUM(allocation.amount) AS amount
                    FROM payment_allocations allocation
                   WHERE allocation.tenant_id = invoice.tenant_id
                     AND allocation.invoice_id = invoice.id
                     AND allocation.created_at < bounds.cutoff
              ) allocations ON TRUE
              LEFT JOIN LATERAL (
                  SELECT SUM(reversal.amount) AS amount
                    FROM payment_allocation_reversals reversal
                    JOIN payment_allocations allocation
                      ON allocation.tenant_id = reversal.tenant_id
                     AND allocation.id = reversal.allocation_id
                   WHERE allocation.tenant_id = invoice.tenant_id
                     AND allocation.invoice_id = invoice.id
                     AND allocation.created_at < bounds.cutoff
                     AND reversal.created_at < bounds.cutoff
              ) reversals ON TRUE
              LEFT JOIN LATERAL (
                  SELECT SUM(note.amount) AS amount
                    FROM credit_notes note
                   WHERE note.tenant_id = invoice.tenant_id
                     AND note.invoice_id = invoice.id
                     AND note.issued_at < bounds.cutoff
              ) credits ON TRUE
             WHERE invoice.tenant_id = %s
               AND invoice.status = 'issued'
               AND invoice.issued_at < bounds.cutoff
        )
    """
    summary_rows = connection.execute(
        balances
        + """
        SELECT currency,
               COUNT(*) AS invoice_count,
               SUM(outstanding_amount) AS total_outstanding,
               SUM(outstanding_amount) FILTER (WHERE due_date >= as_of) AS current,
               SUM(outstanding_amount) FILTER (
                   WHERE due_date < as_of AND as_of - due_date BETWEEN 1 AND 30
               ) AS days_1_30,
               SUM(outstanding_amount) FILTER (
                   WHERE as_of - due_date BETWEEN 31 AND 60
               ) AS days_31_60,
               SUM(outstanding_amount) FILTER (
                   WHERE as_of - due_date BETWEEN 61 AND 90
               ) AS days_61_90,
               SUM(outstanding_amount) FILTER (
                   WHERE as_of - due_date > 90
               ) AS days_91_plus
          FROM invoice_balances
         WHERE outstanding_amount > 0
         GROUP BY currency
         ORDER BY currency
        """,
        (as_of, as_of, timezone, tenant_id),
    ).fetchall()
    rows = connection.execute(
        balances
        + """
        SELECT id, subscriber_id, invoice_number, customer_name_snapshot,
               customer_username_snapshot, issue_date, due_date, currency,
               invoice_total, debited_amount, allocated_amount,
               reversed_allocation_amount, credited_amount, outstanding_amount,
               GREATEST(as_of - due_date, 0) AS days_overdue
          FROM invoice_balances
         WHERE outstanding_amount > 0
         ORDER BY currency, due_date, invoice_number, id
         LIMIT %s OFFSET %s
        """,
        (as_of, as_of, timezone, tenant_id, limit, offset),
    ).fetchall()

    keys = (
        "invoice_id", "subscriber_id", "invoice_number", "customer_name",
        "customer_username", "issue_date", "due_date", "currency",
        "invoice_total", "debited_amount", "allocated_amount",
        "reversed_allocation_amount", "credited_amount", "outstanding_amount",
        "days_overdue",
    )
    items = []
    for row in rows:
        item = dict(zip(keys, row))
        item["aging_bucket"] = _ar_aging_bucket(as_of, item["due_date"])[1]
        items.append(item)
    currency_totals = [
        {
            "currency": row[0],
            "invoice_count": row[1],
            "total_outstanding": row[2] or _ZERO,
            "current": row[3] or _ZERO,
            "days_1_30": row[4] or _ZERO,
            "days_31_60": row[5] or _ZERO,
            "days_61_90": row[6] or _ZERO,
            "days_91_plus": row[7] or _ZERO,
        }
        for row in summary_rows
    ]
    return {
        "as_of": as_of,
        "timezone": timezone,
        "items": items,
        "total": sum(item["invoice_count"] for item in currency_totals),
        "limit": limit,
        "offset": offset,
        "currency_totals": currency_totals,
    }


def get_subscriber_account_statement(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    subscriber_id: str,
    date_from: date,
    date_to: date,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, object]:
    """Return a currency-separated, historical subscriber receivable statement."""
    tenant_id = _tenant_uuid(tenant_id)
    try:
        subscriber_id = str(UUID(subscriber_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("subscriber_id must be a UUID") from exc
    _date_range(date_from, date_to)
    _pagination(limit, offset)
    timezone = _tenant_timezone(connection, tenant_id)
    subscriber = connection.execute(
        """
        SELECT id, full_name, username
          FROM subscribers
         WHERE tenant_id = %s AND id = %s
        """,
        (tenant_id, subscriber_id),
    ).fetchone()
    if subscriber is None:
        raise LookupError("subscriber not found in the active tenant")

    transactions = """
        WITH bounds AS (
            SELECT (%s::date::timestamp AT TIME ZONE %s) AS period_start,
                   ((%s::date + 1)::timestamp AT TIME ZONE %s) AS period_end
        ),
        all_transactions AS (
            SELECT invoice.issued_at AS occurred_at,
                   'invoice_issued'::text AS transaction_type,
                   invoice.invoice_number AS reference,
                   'Invoice issued'::text AS description,
                   invoice.currency,
                   invoice.total AS debit_amount,
                   0::numeric(19,4) AS credit_amount,
                   'invoice'::text AS source_type,
                   invoice.id AS source_id
              FROM invoices invoice
             WHERE invoice.tenant_id = %s
               AND invoice.subscriber_id = %s
               AND invoice.status IN ('issued', 'void')
               AND invoice.issued_at IS NOT NULL
            UNION ALL
            SELECT event.voided_at, 'invoice_void', invoice.invoice_number,
                   event.reason, invoice.currency,
                   0::numeric(19,4), invoice.total,
                   'invoice_void', event.id
              FROM invoice_void_events event
              JOIN invoices invoice
                ON invoice.tenant_id = event.tenant_id
               AND invoice.id = event.invoice_id
             WHERE event.tenant_id = %s AND invoice.subscriber_id = %s
            UNION ALL
            SELECT note.issued_at, 'debit_note', note.debit_note_number,
                   note.reason, note.currency, note.amount,
                   0::numeric(19,4), 'debit_note', note.id
              FROM debit_notes note
              JOIN invoices invoice
                ON invoice.tenant_id = note.tenant_id
               AND invoice.id = note.invoice_id
             WHERE note.tenant_id = %s AND invoice.subscriber_id = %s
            UNION ALL
            SELECT note.issued_at, 'credit_note', note.credit_note_number,
                   note.reason, note.currency, 0::numeric(19,4),
                   note.amount, 'credit_note', note.id
              FROM credit_notes note
              JOIN invoices invoice
                ON invoice.tenant_id = note.tenant_id
               AND invoice.id = note.invoice_id
             WHERE note.tenant_id = %s AND invoice.subscriber_id = %s
            UNION ALL
            SELECT allocation.created_at, 'payment_allocation',
                   allocation.id::text, allocation.reason, allocation.currency,
                   0::numeric(19,4), allocation.amount,
                   'payment_allocation', allocation.id
              FROM payment_allocations allocation
              JOIN invoices invoice
                ON invoice.tenant_id = allocation.tenant_id
               AND invoice.id = allocation.invoice_id
             WHERE allocation.tenant_id = %s AND invoice.subscriber_id = %s
            UNION ALL
            SELECT reversal.created_at, 'allocation_reversal',
                   reversal.id::text, reversal.reason, reversal.currency,
                   reversal.amount, 0::numeric(19,4),
                   'allocation_reversal', reversal.id
              FROM payment_allocation_reversals reversal
              JOIN payment_allocations allocation
                ON allocation.tenant_id = reversal.tenant_id
               AND allocation.id = reversal.allocation_id
              JOIN invoices invoice
                ON invoice.tenant_id = allocation.tenant_id
               AND invoice.id = allocation.invoice_id
             WHERE reversal.tenant_id = %s AND invoice.subscriber_id = %s
        ),
        opening AS (
            SELECT movement.currency,
                   SUM(movement.debit_amount - movement.credit_amount)
                       AS opening_balance
              FROM all_transactions movement
              CROSS JOIN bounds
             WHERE movement.occurred_at < bounds.period_start
             GROUP BY movement.currency
        ),
        period_transactions AS (
            SELECT movement.*
              FROM all_transactions movement
              CROSS JOIN bounds
             WHERE movement.occurred_at >= bounds.period_start
               AND movement.occurred_at < bounds.period_end
        )
    """
    params = (
        date_from, timezone, date_to, timezone,
        tenant_id, subscriber_id, tenant_id, subscriber_id,
        tenant_id, subscriber_id, tenant_id, subscriber_id,
        tenant_id, subscriber_id, tenant_id, subscriber_id,
    )
    total = connection.execute(
        transactions + "SELECT COUNT(*) FROM period_transactions",
        params,
    ).fetchone()[0]
    summary_rows = connection.execute(
        transactions
        + """
        , currencies AS (
            SELECT currency FROM opening
            UNION
            SELECT currency FROM period_transactions
        )
        SELECT currencies.currency,
               COALESCE(opening.opening_balance, 0),
               COALESCE(SUM(period_row.debit_amount), 0),
               COALESCE(SUM(period_row.credit_amount), 0),
               COALESCE(SUM(period_row.debit_amount - period_row.credit_amount), 0)
                   + COALESCE(opening.opening_balance, 0),
               COUNT(period_row.source_id)
          FROM currencies
          LEFT JOIN opening ON opening.currency = currencies.currency
          LEFT JOIN period_transactions period_row
            ON period_row.currency = currencies.currency
         GROUP BY currencies.currency, opening.opening_balance
         ORDER BY currencies.currency
        """,
        params,
    ).fetchall()
    rows = connection.execute(
        transactions
        + """
        SELECT period_row.occurred_at, period_row.transaction_type, period_row.reference,
               period_row.description, period_row.currency, period_row.debit_amount,
               period_row.credit_amount, period_row.source_type, period_row.source_id,
               COALESCE(opening.opening_balance, 0)
               + SUM(period_row.debit_amount - period_row.credit_amount) OVER (
                   PARTITION BY period_row.currency
                   ORDER BY period_row.occurred_at, period_row.transaction_type,
                            period_row.source_type, period_row.source_id
                   ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
               ) AS running_balance
          FROM period_transactions period_row
          LEFT JOIN opening ON opening.currency = period_row.currency
         ORDER BY period_row.occurred_at, period_row.currency, period_row.transaction_type,
                  period_row.source_type, period_row.source_id
         LIMIT %s OFFSET %s
        """,
        (*params, limit, offset),
    ).fetchall()
    keys = (
        "occurred_at", "transaction_type", "reference", "description",
        "currency", "debit_amount", "credit_amount", "source_type",
        "source_id", "running_balance",
    )
    return {
        "subscriber": {
            "subscriber_id": subscriber[0],
            "full_name": subscriber[1],
            "username": subscriber[2],
        },
        "date_from": date_from,
        "date_to": date_to,
        "timezone": timezone,
        "items": [dict(zip(keys, row, strict=True)) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
        "currency_totals": [
            {
                "currency": row[0],
                "opening_balance": row[1],
                "period_debits": row[2],
                "period_credits": row[3],
                "closing_balance": row[4],
                "transaction_count": row[5],
            }
            for row in summary_rows
        ],
    }

