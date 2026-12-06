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

    def cash_balance(as_of_boundary: str) -> dict[str, Decimal]:
        rows = connection.execute(
            f"""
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
                   ), 0) AS cash_balance
              FROM cash_accounts
              LEFT JOIN journal_lines line
                ON line.tenant_id = %s
               AND line.account_id = cash_accounts.id
              LEFT JOIN journal_entries entry
                ON entry.tenant_id = line.tenant_id
               AND entry.id = line.journal_entry_id
               AND entry.status IN ('posted', 'reversed')
               AND entry.effective_at < {as_of_boundary}
             GROUP BY cash_accounts.currency
            """,
            (
                tenant_id, date_from, date_from, tenant_id,
                date_from if as_of_boundary == "((%s::date)::timestamp AT TIME ZONE %s)" else date_to,
                timezone,
            ),
        ).fetchall()
        return {row[0]: row[1] or _ZERO for row in rows}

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
               SUM(-operating_delta) AS operating_cash_flow,
               SUM(-investing_delta) AS investing_cash_flow,
               SUM(-financing_delta) AS financing_cash_flow,
               SUM(cash_delta + operating_delta + investing_delta + financing_delta)
                   AS unclassified_cash_flow
          FROM per_entry
         WHERE cash_delta <> 0
         GROUP BY currency
        """,
        (timezone, timezone, tenant_id, date_from, timezone, date_to, timezone),
    ).fetchall()
    activity = {
        row[0]: {
            "net_change_in_cash": row[1] or _ZERO,
            "operating_cash_flow": row[2] or _ZERO,
            "investing_cash_flow": row[3] or _ZERO,
            "financing_cash_flow": row[4] or _ZERO,
            "unclassified_cash_flow": row[5] or _ZERO,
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
        currency_totals.append(
            {
                "currency": currency,
                "opening_cash": opening_cash,
                "operating_cash_flow": flows.get("operating_cash_flow", _ZERO),
                "investing_cash_flow": flows.get("investing_cash_flow", _ZERO),
                "financing_cash_flow": flows.get("financing_cash_flow", _ZERO),
                "unclassified_cash_flow": unclassified,
                "net_change_in_cash": net_change,
                "closing_cash": opening_cash + net_change,
                "ledger_closing_cash": closing_cash,
                "reconciliation_difference": reconciliation_difference,
                "is_reconciled": reconciliation_difference == _ZERO,
                "classification_complete": unclassified == _ZERO,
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
