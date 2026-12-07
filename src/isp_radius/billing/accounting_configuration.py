"""Tenant-scoped chart-of-accounts and posting-profile configuration."""
from __future__ import annotations

import re
from datetime import date
from uuid import UUID, uuid4

import psycopg

_ACCOUNT_TYPES = {"asset", "liability", "equity", "revenue", "expense"}
_CURRENCIES = re.compile(r"^[A-Z]{3}$")
_ACCOUNT_CODES = re.compile(r"^[A-Z0-9][A-Z0-9._-]{1,31}$")
_PAYMENT_CHANNELS = {"cash", "bank_transfer", "mobile_financial_service", "gateway"}


def _uuid(value: str, field: str) -> str:
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError(f"{field} must be a UUID") from exc


def _currency(value: str) -> str:
    if not isinstance(value, str) or not _CURRENCIES.fullmatch(value):
        raise ValueError("currency must be three uppercase letters")
    return value


def _account_code(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError("account code must be text")
    code = value.strip().upper()
    if not _ACCOUNT_CODES.fullmatch(code):
        raise ValueError(
            "account code must be 2 to 32 uppercase letters, digits, dots, underscores or hyphens"
        )
    return code


def _account_name(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError("account name must be text")
    name = value.strip()
    if not 2 <= len(name) <= 160:
        raise ValueError("account name must contain 2 to 160 characters")
    return name


def _tenant_uuid(value: str) -> str:
    return _uuid(value, "tenant_id")


def list_chart_accounts(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    limit: int = 100,
    offset: int = 0,
    currency: str | None = None,
    account_type: str | None = None,
    is_active: bool | None = None,
) -> dict[str, object]:
    tenant_id = _tenant_uuid(tenant_id)
    if not 1 <= limit <= 500 or not 0 <= offset <= 1_000_000:
        raise ValueError("account pagination is outside the supported range")
    clauses = ["tenant_id = %s"]
    params: list[object] = [tenant_id]
    if currency is not None:
        clauses.append("currency = %s")
        params.append(_currency(currency))
    if account_type is not None:
        if account_type not in _ACCOUNT_TYPES:
            raise ValueError("unsupported account_type")
        clauses.append("account_type = %s")
        params.append(account_type)
    if is_active is not None:
        if not isinstance(is_active, bool):
            raise TypeError("is_active must be a boolean")
        clauses.append("is_active = %s")
        params.append(is_active)
    where = " AND ".join(clauses)
    total = connection.execute(
        f"SELECT COUNT(*) FROM chart_of_accounts WHERE {where}",
        params,
    ).fetchone()[0]
    rows = connection.execute(
        f"""
        SELECT id, code, name, account_type, currency,
               is_control_account, is_active
          FROM chart_of_accounts
         WHERE {where}
         ORDER BY code, id
         LIMIT %s OFFSET %s
        """,
        [*params, limit, offset],
    ).fetchall()
    keys = (
        "id", "code", "name", "account_type", "currency",
        "is_control_account", "is_active",
    )
    return {
        "items": [dict(zip(keys, row, strict=True)) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def create_chart_account(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    code: str,
    name: str,
    account_type: str,
    currency: str,
) -> dict[str, object]:
    tenant_id = _tenant_uuid(tenant_id)
    code, name, currency = _account_code(code), _account_name(name), _currency(currency)
    if account_type not in _ACCOUNT_TYPES:
        raise ValueError("unsupported account_type")
    row = connection.execute(
        """
        INSERT INTO chart_of_accounts (
            id, tenant_id, code, name, account_type, currency,
            is_control_account, is_active
        ) VALUES (%s, %s, %s, %s, %s, %s, FALSE, TRUE)
        RETURNING id, code, name, account_type, currency,
                  is_control_account, is_active
        """,
        (str(uuid4()), tenant_id, code, name, account_type, currency),
    ).fetchone()
    keys = (
        "id", "code", "name", "account_type", "currency",
        "is_control_account", "is_active",
    )
    return dict(zip(keys, row, strict=True))


def update_chart_account(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    account_id: str,
    name: str | None = None,
    is_active: bool | None = None,
) -> dict[str, object]:
    tenant_id = _tenant_uuid(tenant_id)
    account_id = _uuid(account_id, "account_id")
    if name is None and is_active is None:
        raise ValueError("at least one mutable account field is required")
    normalized_name = _account_name(name) if name is not None else None
    if is_active is not None and not isinstance(is_active, bool):
        raise TypeError("is_active must be a boolean")
    current = connection.execute(
        """
        SELECT id, code, name, account_type, currency,
               is_control_account, is_active
          FROM chart_of_accounts
         WHERE tenant_id = %s AND id = %s
         FOR UPDATE
        """,
        (tenant_id, account_id),
    ).fetchone()
    if current is None:
        raise LookupError("account not found in the active tenant")
    if is_active is False and current[6] is True:
        referenced = connection.execute(
            """
            SELECT EXISTS (
                SELECT 1 FROM invoice_posting_profiles
                 WHERE tenant_id = %s
                   AND %s IN (
                       receivable_account_id, service_revenue_account_id,
                       tax_payable_account_id
                   )
            ) OR EXISTS (
                SELECT 1 FROM payment_posting_profiles
                 WHERE tenant_id = %s
                   AND %s IN (settlement_account_id, customer_credit_account_id)
            ) OR EXISTS (
                SELECT 1 FROM fiscal_period_closing_profiles
                 WHERE tenant_id = %s AND retained_earnings_account_id = %s
            ) OR EXISTS (
                SELECT 1 FROM fiscal_period_closing_entries
                 WHERE tenant_id = %s AND retained_earnings_account_id = %s
            ) OR EXISTS (
                SELECT 1 FROM cash_flow_account_profiles
                 WHERE tenant_id = %s AND account_id = %s
            )
            """,
            (tenant_id, account_id, tenant_id, account_id,
             tenant_id, account_id, tenant_id, account_id,
             tenant_id, account_id),
        ).fetchone()[0]
        if referenced:
            raise ValueError(
                "account is referenced by a posting profile or cash-flow profile and cannot be deactivated"
            )
    row = connection.execute(
        """
        UPDATE chart_of_accounts
           SET name = COALESCE(%s, name),
               is_active = COALESCE(%s, is_active)
         WHERE tenant_id = %s AND id = %s
        RETURNING id, code, name, account_type, currency,
                  is_control_account, is_active
        """,
        (normalized_name, is_active, tenant_id, account_id),
    ).fetchone()
    keys = (
        "id", "code", "name", "account_type", "currency",
        "is_control_account", "is_active",
    )
    return dict(zip(keys, row, strict=True))


def _validate_posting_accounts(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    currency: str,
    requirements: list[tuple[str, str]],
) -> list[str]:
    normalized = [
        (_uuid(account_id, "account_id"), expected_type)
        for account_id, expected_type in requirements
    ]
    unique_ids = sorted({account_id for account_id, _ in normalized})
    rows = connection.execute(
        """
        SELECT id, account_type, currency, is_active
          FROM chart_of_accounts
         WHERE tenant_id = %s AND id = ANY(%s::uuid[])
         ORDER BY id
         FOR UPDATE
        """,
        (tenant_id, [UUID(account_id) for account_id in unique_ids]),
    ).fetchall()
    accounts = {
        str(row[0]): {"account_type": row[1], "currency": row[2], "is_active": row[3]}
        for row in rows
    }
    if len(accounts) != len(unique_ids):
        raise LookupError("posting account not found in the active tenant")
    for account_id, expected_type in normalized:
        account = accounts[account_id]
        if account["account_type"] != expected_type:
            raise ValueError(f"posting account must have account_type {expected_type}")
        if account["currency"] != currency:
            raise ValueError("posting account currency does not match the profile currency")
        if not account["is_active"]:
            raise ValueError("posting account must be active")
    return [account_id for account_id, _ in normalized]


def list_posting_profiles(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
) -> dict[str, list[dict[str, object]]]:
    tenant_id = _tenant_uuid(tenant_id)
    invoice_rows = connection.execute(
        """
        SELECT profile.currency, profile.receivable_account_id,
               receivable.code, receivable.name,
               profile.service_revenue_account_id, revenue.code, revenue.name,
               profile.tax_payable_account_id, tax.code, tax.name
          FROM invoice_posting_profiles profile
          JOIN chart_of_accounts receivable
            ON receivable.tenant_id = profile.tenant_id
           AND receivable.id = profile.receivable_account_id
          JOIN chart_of_accounts revenue
            ON revenue.tenant_id = profile.tenant_id
           AND revenue.id = profile.service_revenue_account_id
          LEFT JOIN chart_of_accounts tax
            ON tax.tenant_id = profile.tenant_id
           AND tax.id = profile.tax_payable_account_id
         WHERE profile.tenant_id = %s
         ORDER BY profile.currency
        """,
        (tenant_id,),
    ).fetchall()
    payment_rows = connection.execute(
        """
        SELECT profile.currency, profile.channel,
               profile.settlement_account_id, settlement.code, settlement.name,
               profile.customer_credit_account_id, credit.code, credit.name
          FROM payment_posting_profiles profile
          JOIN chart_of_accounts settlement
            ON settlement.tenant_id = profile.tenant_id
           AND settlement.id = profile.settlement_account_id
          JOIN chart_of_accounts credit
            ON credit.tenant_id = profile.tenant_id
           AND credit.id = profile.customer_credit_account_id
         WHERE profile.tenant_id = %s
         ORDER BY profile.currency, profile.channel
        """,
        (tenant_id,),
    ).fetchall()
    return {
        "invoice_profiles": [
            {
                "currency": row[0],
                "receivable_account": {"id": row[1], "code": row[2], "name": row[3]},
                "service_revenue_account": {"id": row[4], "code": row[5], "name": row[6]},
                "tax_payable_account": (
                    {"id": row[7], "code": row[8], "name": row[9]}
                    if row[7] is not None else None
                ),
            }
            for row in invoice_rows
        ],
        "payment_profiles": [
            {
                "currency": row[0],
                "channel": row[1],
                "settlement_account": {"id": row[2], "code": row[3], "name": row[4]},
                "customer_credit_account": {"id": row[5], "code": row[6], "name": row[7]},
            }
            for row in payment_rows
        ],
    }


def configure_invoice_posting_profile(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    currency: str,
    receivable_account_id: str,
    service_revenue_account_id: str,
    tax_payable_account_id: str | None,
) -> dict[str, object]:
    tenant_id, currency = _tenant_uuid(tenant_id), _currency(currency)
    requirements = [
        (receivable_account_id, "asset"),
        (service_revenue_account_id, "revenue"),
    ]
    if tax_payable_account_id is not None:
        requirements.append((tax_payable_account_id, "liability"))
    validated_ids = _validate_posting_accounts(
        connection, tenant_id=tenant_id, currency=currency, requirements=requirements
    )
    receivable_id, revenue_id = validated_ids[:2]
    tax_id = validated_ids[2] if len(validated_ids) == 3 else None
    account_ids = [receivable_id, revenue_id]
    if tax_id is not None:
        account_ids.append(tax_id)
    if len(set(account_ids)) != len(account_ids):
        raise ValueError("invoice posting accounts must be distinct")
    row = connection.execute(
        """
        INSERT INTO invoice_posting_profiles (
            tenant_id, currency, receivable_account_id,
            service_revenue_account_id, tax_payable_account_id
        ) VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (tenant_id, currency) DO UPDATE
            SET receivable_account_id = EXCLUDED.receivable_account_id,
                service_revenue_account_id = EXCLUDED.service_revenue_account_id,
                tax_payable_account_id = EXCLUDED.tax_payable_account_id
        RETURNING tenant_id, currency, receivable_account_id,
                  service_revenue_account_id, tax_payable_account_id
        """,
        (tenant_id, currency, receivable_id, revenue_id, tax_id),
    ).fetchone()
    return {
        "tenant_id": row[0],
        "currency": row[1],
        "receivable_account_id": row[2],
        "service_revenue_account_id": row[3],
        "tax_payable_account_id": row[4],
    }


def configure_payment_posting_profile(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    currency: str,
    channel: str,
    settlement_account_id: str,
    customer_credit_account_id: str,
) -> dict[str, object]:
    tenant_id, currency = _tenant_uuid(tenant_id), _currency(currency)
    if channel not in _PAYMENT_CHANNELS:
        raise ValueError("unsupported payment channel")
    settlement_id, credit_id = _validate_posting_accounts(
        connection,
        tenant_id=tenant_id,
        currency=currency,
        requirements=[
            (settlement_account_id, "asset"),
            (customer_credit_account_id, "liability"),
        ],
    )
    if settlement_id == credit_id:
        raise ValueError("payment posting accounts must be distinct")
    row = connection.execute(
        """
        INSERT INTO payment_posting_profiles (
            tenant_id, currency, channel,
            settlement_account_id, customer_credit_account_id
        ) VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (tenant_id, currency, channel) DO UPDATE
            SET settlement_account_id = EXCLUDED.settlement_account_id,
                customer_credit_account_id = EXCLUDED.customer_credit_account_id
        RETURNING tenant_id, currency, channel,
                  settlement_account_id, customer_credit_account_id
        """,
        (tenant_id, currency, channel, settlement_id, credit_id),
    ).fetchone()
    return {
        "tenant_id": row[0],
        "currency": row[1],
        "channel": row[2],
        "settlement_account_id": row[3],
        "customer_credit_account_id": row[4],
    }



_CASH_FLOW_CLASSIFICATIONS = {"cash_equivalent", "operating", "investing", "financing"}


def configure_cash_flow_account_profile(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    account_id: str,
    classification: str,
    effective_from: date,
    reason: str,
    configured_by: str,
) -> dict[str, object]:
    tenant_id = _tenant_uuid(tenant_id)
    account_id = _uuid(account_id, "account_id")
    configured_by = _uuid(configured_by, "configured_by")
    if classification not in _CASH_FLOW_CLASSIFICATIONS:
        raise ValueError("unsupported cash-flow classification")
    if not isinstance(effective_from, date):
        raise TypeError("effective_from must be a calendar date")
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
        raise ValueError("cash-flow profile reason must contain 3 to 500 characters")
    reason = reason.strip()

    with connection.transaction():
        tenant = connection.execute(
            "SELECT timezone FROM tenants WHERE id = %s FOR UPDATE",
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
            raise LookupError("account not found in the active tenant")
        if not account[5]:
            raise ValueError("cash-flow profile account must be active")
        if classification == "cash_equivalent" and account[3] != "asset":
            raise ValueError("cash-equivalent accounts must have account_type asset")

        current = connection.execute(
            """
            SELECT classification, effective_from
              FROM cash_flow_account_profiles
             WHERE tenant_id = %s AND account_id = %s
               AND effective_to IS NULL
             FOR UPDATE
            """,
            (tenant_id, account_id),
        ).fetchone()
        if current is not None:
            current_classification, current_from = current
            if current_classification == "cash_equivalent" or classification == "cash_equivalent":
                raise ValueError(
                    "cash-equivalent designation is permanent; configure a new asset "
                    "account to change it"
                )
            if classification == current_classification:
                raise ValueError(
                    "new cash-flow classification must differ from the current "
                    "classification"
                )
            if effective_from <= current_from:
                raise ValueError(
                    "new cash-flow classification must start after the current profile"
                )
            tenant_today = connection.execute(
                "SELECT (clock_timestamp() AT TIME ZONE %s)::date",
                (tenant[0],),
            ).fetchone()[0]
            if effective_from < tenant_today:
                raise ValueError(
                    "cash-flow reclassification must be effective today or later"
                )
            connection.execute(
                """
                UPDATE cash_flow_account_profiles
                   SET effective_to = %s
                 WHERE tenant_id = %s AND account_id = %s
                   AND effective_to IS NULL
                """,
                (effective_from, tenant_id, account_id),
            )

        row = connection.execute(
            """
            INSERT INTO cash_flow_account_profiles (
                tenant_id, account_id, classification, effective_from,
                configured_by, reason
            ) VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING tenant_id, account_id, classification,
                      effective_from, effective_to, configured_by, reason, created_at
            """,
            (tenant_id, account_id, classification, effective_from, configured_by, reason),
        ).fetchone()
    return {
        "tenant_id": row[0],
        "account_id": row[1],
        "classification": row[2],
        "effective_from": row[3],
        "effective_to": row[4],
        "configured_by": row[5],
        "reason": row[6],
        "created_at": row[7],
        "account": {
            "code": account[1],
            "name": account[2],
            "account_type": account[3],
            "currency": account[4],
        },
    }


def list_cash_flow_account_profiles(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
) -> dict[str, list[dict[str, object]]]:
    tenant_id = _tenant_uuid(tenant_id)
    rows = connection.execute(
        """
        SELECT profile.account_id, account.code, account.name,
               account.account_type, account.currency,
               profile.classification, profile.effective_from,
               profile.effective_to, profile.configured_by,
               profile.reason, profile.created_at
          FROM cash_flow_account_profiles profile
          JOIN chart_of_accounts account
            ON account.tenant_id = profile.tenant_id
           AND account.id = profile.account_id
         WHERE profile.tenant_id = %s
         ORDER BY account.currency, account.code, profile.effective_from
        """,
        (tenant_id,),
    ).fetchall()
    return {
        "items": [
            {
                "account_id": row[0],
                "account_code": row[1],
                "account_name": row[2],
                "account_type": row[3],
                "currency": row[4],
                "classification": row[5],
                "effective_from": row[6],
                "effective_to": row[7],
                "configured_by": row[8],
                "reason": row[9],
                "created_at": row[10],
            }
            for row in rows
        ]
    }
