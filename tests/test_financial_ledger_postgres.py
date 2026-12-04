"""PostgreSQL integration tests for the financial journal integrity boundary."""

import os
from pathlib import Path
from uuid import uuid4

import pytest

psycopg = pytest.importorskip("psycopg")
DATABASE_URL = os.getenv("DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="DATABASE_URL is not configured")


def _ensure_schema(connection):
    root = Path(__file__).parents[1]
    if connection.execute("SELECT to_regclass('public.journal_entries')").fetchone()[0] is None:
        for migration in sorted((root / "migrations").glob("[0-9][0-9][0-9][0-9]_*.sql")):
            connection.execute(migration.read_text(encoding="utf-8"))
    elif connection.execute(
        "SELECT to_regclass('public.journal_entries_header_guard')"
    ).fetchone()[0] is None:
        migration = root / "migrations" / "0028_financial_ledger_hardening.sql"
        connection.execute(migration.read_text(encoding="utf-8"))


def _create_tenant_and_accounts(connection):
    tenant_id = str(uuid4())
    debit_account_id, credit_account_id = str(uuid4()), str(uuid4())
    connection.execute(
        """
        INSERT INTO tenants (id, name, slug, default_currency, timezone)
        VALUES (%s, 'Ledger Integrity Tenant', %s, 'BDT', 'Asia/Dhaka')
        """,
        (tenant_id, f"ledger-{tenant_id[:8]}"),
    )
    connection.execute(
        """
        INSERT INTO chart_of_accounts
            (id, tenant_id, code, name, account_type, currency)
        VALUES
            (%s, %s, '1000', 'Cash at Bank', 'asset', 'BDT'),
            (%s, %s, '4000', 'Service Revenue', 'revenue', 'BDT')
        """,
        (debit_account_id, tenant_id, credit_account_id, tenant_id),
    )
    return tenant_id, debit_account_id, credit_account_id


def _insert_journal(connection, tenant_id, reference, reversal_of=None):
    journal_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO journal_entries
            (id, tenant_id, reference, description, effective_at, reversal_of)
        VALUES (%s, %s, %s, 'Integration test journal', now(), %s)
        """,
        (journal_id, tenant_id, reference, reversal_of),
    )
    return journal_id


def _insert_line(connection, tenant_id, journal_id, account_id, line_no, side, amount,
                 currency="BDT"):
    line_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO journal_lines
            (id, tenant_id, journal_entry_id, account_id, line_number, side, amount, currency)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (line_id, tenant_id, journal_id, account_id, line_no, side, amount, currency),
    )
    return line_id


def test_posted_journal_is_immutable_and_account_currency_is_enforced():
    with psycopg.connect(DATABASE_URL) as connection:
        _ensure_schema(connection)
        tenant_id, debit_account, credit_account = _create_tenant_and_accounts(connection)
        journal_id = _insert_journal(connection, tenant_id, f"posted-{uuid4()}")
        debit_line = _insert_line(
            connection, tenant_id, journal_id, debit_account, 1, "debit", 1250
        )
        _insert_line(
            connection, tenant_id, journal_id, credit_account, 2, "credit", 1250
        )
        connection.execute(
            "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
            (tenant_id, journal_id),
        )

        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "UPDATE journal_entries SET description = 'tampered' WHERE tenant_id = %s AND id = %s",
                (tenant_id, journal_id),
            )
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "UPDATE journal_lines SET amount = 1 WHERE tenant_id = %s AND id = %s",
                (tenant_id, debit_line),
            )
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "DELETE FROM journal_lines WHERE tenant_id = %s AND id = %s",
                (tenant_id, debit_line),
            )
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "DELETE FROM journal_entries WHERE tenant_id = %s AND id = %s",
                (tenant_id, journal_id),
            )
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "UPDATE journal_entries SET status = 'draft' WHERE tenant_id = %s AND id = %s",
                (tenant_id, journal_id),
            )

        draft_id = _insert_journal(connection, tenant_id, f"currency-{uuid4()}")
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "UPDATE journal_lines SET journal_entry_id = %s WHERE tenant_id = %s AND id = %s",
                (draft_id, tenant_id, debit_line),
            )
        with pytest.raises(psycopg.errors.ForeignKeyViolation), connection.transaction():
            _insert_line(
                connection, tenant_id, draft_id, debit_account, 1, "debit", 100, currency="USD"
            )


def test_posted_journal_must_balance_and_reversal_must_exactly_invert():
    with psycopg.connect(DATABASE_URL) as connection:
        _ensure_schema(connection)
        tenant_id, debit_account, credit_account = _create_tenant_and_accounts(connection)

        unbalanced_id = _insert_journal(connection, tenant_id, f"unbalanced-{uuid4()}")
        _insert_line(
            connection, tenant_id, unbalanced_id, debit_account, 1, "debit", 100
        )
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(
                "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
                (tenant_id, unbalanced_id),
            )

        original_id = _insert_journal(connection, tenant_id, f"original-{uuid4()}")
        _insert_line(
            connection, tenant_id, original_id, debit_account, 1, "debit", 900
        )
        _insert_line(
            connection, tenant_id, original_id, credit_account, 2, "credit", 900
        )
        connection.execute(
            "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
            (tenant_id, original_id),
        )

        reversal_id = _insert_journal(
            connection, tenant_id, f"reversal-{uuid4()}", reversal_of=original_id
        )
        _insert_line(
            connection, tenant_id, reversal_id, credit_account, 1, "debit", 900
        )
        _insert_line(
            connection, tenant_id, reversal_id, debit_account, 2, "credit", 900
        )
        connection.execute(
            "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
            (tenant_id, reversal_id),
        )
        connection.execute(
            "UPDATE journal_entries SET status = 'reversed' WHERE tenant_id = %s AND id = %s",
            (tenant_id, original_id),
        )

        state = connection.execute(
            """
            SELECT original.status, reversal.status, reversal.reversal_of
              FROM journal_entries original
              JOIN journal_entries reversal
                ON reversal.tenant_id = original.tenant_id
               AND reversal.reversal_of = original.id
             WHERE original.tenant_id = %s AND original.id = %s
            """,
            (tenant_id, original_id),
        ).fetchone()
        assert state == ("reversed", "posted", original_id)
