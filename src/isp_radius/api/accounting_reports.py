"""Read-only operator APIs for tenant-scoped accounting reports."""
from __future__ import annotations

import csv
from datetime import date
from decimal import Decimal
from io import StringIO
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, Response

from isp_radius.billing.ar_aging_pdf import render_ar_aging_pdf
from isp_radius.billing.ar_aging_xlsx import render_ar_aging_xlsx
from isp_radius.billing.financial_statement_xlsx import (
    render_balance_sheet_xlsx,
    render_cash_flow_statement_xlsx,
    render_income_statement_xlsx,
)
from isp_radius.billing.financial_statement_pdf import (
    render_balance_sheet_pdf,
    render_cash_flow_statement_pdf,
    render_general_ledger_pdf,
    render_income_statement_pdf,
    render_trial_balance_pdf,
)
from isp_radius.billing.general_ledger_xlsx import render_general_ledger_xlsx
from isp_radius.billing.reports import (
    get_ar_aging_report,
    get_balance_sheet,
    get_cash_flow_statement,
    get_general_ledger,
    get_income_statement,
    get_journal_entries,
    get_journal_entry,
    get_subscriber_account_statement,
    get_trial_balance,
)
from isp_radius.billing.subscriber_statement_pdf import render_subscriber_statement_pdf
from isp_radius.billing.trial_balance_xlsx import render_trial_balance_xlsx
from isp_radius.security.operator_auth import OperatorPrincipal


def _response(value: object) -> JSONResponse:
    def encode(item):
        if isinstance(item, Decimal):
            return format(item, "f")
        if isinstance(item, UUID):
            return str(item)
        if hasattr(item, "isoformat"):
            return item.isoformat()
        if isinstance(item, dict):
            return {key: encode(part) for key, part in item.items()}
        if isinstance(item, list):
            return [encode(part) for part in item]
        return item

    return JSONResponse(content=encode(value))


def create_accounting_reports_router(*, database_dependency, require_permission) -> APIRouter:
    router = APIRouter()
    database_injection = Depends(database_dependency)
    billing_read_injection = Depends(require_permission("billing:read"))


    @router.get("/operator/reports/billing/subscribers/{subscriber_id}/account-statement")
    def subscriber_account_statement(
        subscriber_id: str,
        date_from: date,
        date_to: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ):
        try:
            return _response(
                get_subscriber_account_statement(
                    connection,
                    tenant_id=principal.tenant_id,
                    subscriber_id=subscriber_id,
                    date_from=date_from,
                    date_to=date_to,
                    limit=limit,
                    offset=offset,
                )
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Subscriber not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @router.get(
        "/operator/reports/billing/subscribers/{subscriber_id}/account-statement/pdf"
    )
    def subscriber_account_statement_pdf(
        subscriber_id: str,
        date_from: date,
        date_to: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            statement = get_subscriber_account_statement(
                connection,
                tenant_id=principal.tenant_id,
                subscriber_id=subscriber_id,
                date_from=date_from,
                date_to=date_to,
                limit=500,
                offset=0,
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Subscriber not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        if statement["total"] > 500:
            raise HTTPException(
                status_code=422,
                detail="Statement exceeds the 500-transaction PDF limit; narrow the date range",
            )
        pdf = render_subscriber_statement_pdf(statement)
        filename = f"subscriber-statement-{statement['subscriber']['subscriber_id']}.pdf"
        return Response(
            content=pdf,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/reports/accounting/trial-balance.pdf")
    def trial_balance_pdf(
        as_of: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            report = get_trial_balance(
                connection, tenant_id=principal.tenant_id, as_of=as_of
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

        if len(report["accounts"]) > 500:
            raise HTTPException(
                status_code=422,
                detail="Trial balance exceeds the 500-account PDF limit; use the JSON endpoint",
            )

        return Response(
            content=render_trial_balance_pdf(report),
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="trial-balance-{as_of.isoformat()}.pdf"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/reports/accounting/trial-balance.csv")
    def trial_balance_csv(
        as_of: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            report = get_trial_balance(
                connection, tenant_id=principal.tenant_id, as_of=as_of
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

        if len(report["accounts"]) > 500:
            raise HTTPException(
                status_code=422,
                detail="Trial balance exceeds the 500-account CSV limit; use the JSON endpoint",
            )

        output = StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow([
            "Record Type", "Account ID", "Account Code", "Account Name",
            "Account Type", "Currency", "Active", "Debit Total",
            "Credit Total", "Normal Balance", "Currency Debit Total",
            "Currency Credit Total", "Debit/Credit Difference",
        ])

        def safe_cell(value):
            if isinstance(value, str):
                probe = value.lstrip()
                if probe.startswith(("=", "+", "-", "@")):
                    return "'" + value
            return value

        for account in report["accounts"]:
            writer.writerow(safe_cell(value) for value in [
                "ACCOUNT", account["account_id"], account["code"],
                account["name"], account["account_type"], account["currency"],
                account["is_active"], account["debit_total"],
                account["credit_total"], account["normal_balance"], "", "", "",
            ])

        for totals in report["currency_totals"]:
            writer.writerow(safe_cell(value) for value in [
                "CURRENCY_TOTAL", "", "", "", "", totals["currency"], "",
                "", "", "", totals["debit_total"], totals["credit_total"],
                totals["difference"],
            ])

        return Response(
            content=output.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="trial-balance-{as_of.isoformat()}.csv"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/reports/accounting/trial-balance.xlsx")
    def trial_balance_xlsx(
        as_of: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            report = get_trial_balance(
                connection, tenant_id=principal.tenant_id, as_of=as_of
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

        if len(report["accounts"]) > 500:
            raise HTTPException(
                status_code=422,
                detail="Trial balance exceeds the 500-account XLSX limit; use the JSON endpoint",
            )

        return Response(
            content=render_trial_balance_xlsx(report),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="trial-balance-{as_of.isoformat()}.xlsx"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/reports/accounting/trial-balance")
    def trial_balance(
        as_of: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            return _response(
                get_trial_balance(
                    connection, tenant_id=principal.tenant_id, as_of=as_of
                )
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @router.get("/operator/reports/accounting/accounts-receivable-aging")
    def accounts_receivable_aging(
        as_of: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ):
        try:
            return _response(
                get_ar_aging_report(
                    connection,
                    tenant_id=principal.tenant_id,
                    as_of=as_of,
                    limit=limit,
                    offset=offset,
                )
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None


    @router.get("/operator/reports/accounting/accounts-receivable-aging.pdf")
    def ar_aging_pdf(
        as_of: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            report = get_ar_aging_report(
                connection,
                tenant_id=principal.tenant_id,
                as_of=as_of,
                limit=500,
                offset=0,
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        if report["total"] > 500:
            raise HTTPException(
                status_code=422,
                detail="Aging report exceeds the 500-invoice PDF limit; narrow the as-of report",
            )
        pdf = render_ar_aging_pdf(report)
        return Response(
            content=pdf,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="ar-aging-{as_of.isoformat()}.pdf"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/reports/accounting/accounts-receivable-aging.xlsx")
    def ar_aging_xlsx(
        as_of: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            report = get_ar_aging_report(
                connection,
                tenant_id=principal.tenant_id,
                as_of=as_of,
                limit=500,
                offset=0,
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        if report["total"] > 500:
            raise HTTPException(
                status_code=422,
                detail="Aging report exceeds the 500-invoice XLSX limit; narrow the as-of report",
            )
        return Response(
            content=render_ar_aging_xlsx(report),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="ar-aging-{as_of.isoformat()}.xlsx"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/reports/accounting/accounts-receivable-aging.csv")
    def accounts_receivable_aging_csv(
        as_of: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            report = get_ar_aging_report(
                connection,
                tenant_id=principal.tenant_id,
                as_of=as_of,
                limit=500,
                offset=0,
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        if report["total"] > 500:
            raise HTTPException(
                status_code=422,
                detail="Aging report exceeds the 500-invoice CSV limit; use the paginated JSON endpoint or narrow the report",
            )
        output = StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow([
            "Invoice ID", "Subscriber ID", "Invoice Number", "Customer Name",
            "Customer Username", "Issue Date", "Due Date", "Currency",
            "Invoice Total", "Debit Notes", "Allocated", "Reversed Allocations",
            "Credit Notes", "Outstanding", "Days Overdue", "Aging Bucket",
        ])
        def safe_cell(value):
            if isinstance(value, str):
                probe = value.lstrip()
                if probe.startswith(("=", "+", "-", "@")):
                    return "'" + value
            return value

        for item in report["items"]:
            writer.writerow(safe_cell(value) for value in [
                item["invoice_id"], item["subscriber_id"], item["invoice_number"],
                item["customer_name"], item["customer_username"], item["issue_date"],
                item["due_date"], item["currency"], item["invoice_total"],
                item["debited_amount"], item["allocated_amount"],
                item["reversed_allocation_amount"], item["credited_amount"],
                item["outstanding_amount"], item["days_overdue"], item["aging_bucket"],
            ])
        content = output.getvalue()
        return Response(
            content=content,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="ar-aging-{as_of.isoformat()}.csv"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/reports/accounting/balance-sheet.pdf")
    def balance_sheet_pdf(
        as_of: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            report = get_balance_sheet(
                connection, tenant_id=principal.tenant_id, as_of=as_of
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

        account_count = sum(
            len(report[section])
            for section in ("assets", "liabilities", "equity_accounts")
        )
        if account_count > 500:
            raise HTTPException(
                status_code=422,
                detail="Balance sheet exceeds the 500-account PDF limit; use the JSON endpoint",
            )

        return Response(
            content=render_balance_sheet_pdf(report),
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="balance-sheet-{as_of.isoformat()}.pdf"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/reports/accounting/balance-sheet.xlsx")
    def balance_sheet_xlsx(
        as_of: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            report = get_balance_sheet(
                connection, tenant_id=principal.tenant_id, as_of=as_of
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

        account_count = sum(
            len(report[section])
            for section in ("assets", "liabilities", "equity_accounts")
        )
        if account_count > 500:
            raise HTTPException(
                status_code=422,
                detail="Balance sheet exceeds the 500-account XLSX limit; use the JSON endpoint",
            )

        return Response(
            content=render_balance_sheet_xlsx(report),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="balance-sheet-{as_of.isoformat()}.xlsx"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/reports/accounting/balance-sheet.csv")
    def balance_sheet_csv(
        as_of: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            report = get_balance_sheet(
                connection, tenant_id=principal.tenant_id, as_of=as_of
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

        account_count = sum(
            len(report[section])
            for section in ("assets", "liabilities", "equity_accounts")
        )
        if account_count > 500:
            raise HTTPException(
                status_code=422,
                detail="Balance sheet exceeds the 500-account CSV limit; narrow the report or use the JSON endpoint",
            )

        output = StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow([
            "Record Type", "Section", "Account ID", "Account Code",
            "Account Name", "Currency", "Active", "Debit Total",
            "Credit Total", "Normal Balance", "Assets", "Liabilities",
            "Equity Accounts", "Unclosed Accumulated Earnings",
            "Total Equity", "Total Liabilities and Equity",
            "Balance Difference", "Balanced",
        ])

        def safe_cell(value):
            if isinstance(value, str):
                probe = value.lstrip()
                if probe.startswith(("=", "+", "-", "@")):
                    return "'" + value
            return value

        for section, label in (
            ("assets", "ASSETS"),
            ("liabilities", "LIABILITIES"),
            ("equity_accounts", "EQUITY"),
        ):
            for account in report[section]:
                writer.writerow(safe_cell(value) for value in [
                    "ACCOUNT", label, account["account_id"], account["code"],
                    account["name"], account["currency"], account["is_active"],
                    account["debit_total"], account["credit_total"],
                    account["normal_balance"], "", "", "", "", "", "", "", "",
                ])

        for totals in report["currency_totals"]:
            writer.writerow(safe_cell(value) for value in [
                "CURRENCY_TOTAL", "", "", "", "", totals["currency"], "", "",
                "", "", totals["assets"], totals["liabilities"],
                totals["equity_accounts"],
                totals["unclosed_accumulated_earnings"], totals["total_equity"],
                totals["total_liabilities_and_equity"],
                totals["balance_difference"], totals["is_balanced"],
            ])

        return Response(
            content=output.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="balance-sheet-{as_of.isoformat()}.csv"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/reports/accounting/balance-sheet")
    def balance_sheet(
        as_of: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            return _response(
                get_balance_sheet(
                    connection, tenant_id=principal.tenant_id, as_of=as_of
                )
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @router.get("/operator/reports/accounting/income-statement.pdf")
    def income_statement_pdf(
        date_from: date,
        date_to: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            report = get_income_statement(
                connection,
                tenant_id=principal.tenant_id,
                date_from=date_from,
                date_to=date_to,
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

        if len(report["accounts"]) > 500:
            raise HTTPException(
                status_code=422,
                detail="Income statement exceeds the 500-account PDF limit; use the JSON endpoint",
            )

        return Response(
            content=render_income_statement_pdf(report),
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="income-statement-{date_from.isoformat()}-to-{date_to.isoformat()}.pdf"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/reports/accounting/income-statement.xlsx")
    def income_statement_xlsx(
        date_from: date,
        date_to: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            report = get_income_statement(
                connection,
                tenant_id=principal.tenant_id,
                date_from=date_from,
                date_to=date_to,
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

        if len(report["accounts"]) > 500:
            raise HTTPException(
                status_code=422,
                detail="Income statement exceeds the 500-account XLSX limit; use the JSON endpoint",
            )

        return Response(
            content=render_income_statement_xlsx(report),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="income-statement-{date_from.isoformat()}-to-{date_to.isoformat()}.xlsx"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/reports/accounting/income-statement.csv")
    def income_statement_csv(
        date_from: date,
        date_to: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            report = get_income_statement(
                connection,
                tenant_id=principal.tenant_id,
                date_from=date_from,
                date_to=date_to,
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

        if len(report["accounts"]) > 500:
            raise HTTPException(
                status_code=422,
                detail="Income statement exceeds the 500-account CSV limit; use the JSON endpoint",
            )

        output = StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow([
            "Record Type", "Account ID", "Account Code", "Account Name",
            "Account Type", "Currency", "Basis", "Date From", "Date To",
            "Debit Total", "Credit Total", "Reported Amount", "Revenue",
            "Expense", "Net Income",
        ])

        def safe_cell(value):
            if isinstance(value, str):
                probe = value.lstrip()
                if probe.startswith(("=", "+", "-", "@")):
                    return "'" + value
            return value

        for account in report["accounts"]:
            writer.writerow(safe_cell(value) for value in [
                "ACCOUNT", account["account_id"], account["code"],
                account["name"], account["account_type"], account["currency"],
                "posted_journal_activity", report["date_from"], report["date_to"],
                account["debit_total"], account["credit_total"],
                account["reported_amount"], "", "", "",
            ])

        for totals in report["currency_totals"]:
            writer.writerow(safe_cell(value) for value in [
                "CURRENCY_TOTAL", "", "", "", "", totals["currency"],
                "posted_journal_activity", report["date_from"], report["date_to"], "", "", "",
                totals["revenue"], totals["expense"], totals["net_income"],
            ])

        return Response(
            content=output.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="income-statement-{date_from.isoformat()}-to-{date_to.isoformat()}.csv"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/reports/accounting/income-statement")
    def income_statement(
        date_from: date,
        date_to: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            return _response(
                get_income_statement(
                    connection,
                    tenant_id=principal.tenant_id,
                    date_from=date_from,
                    date_to=date_to,
                )
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @router.get("/operator/reports/accounting/cash-flow-statement.pdf")
    def cash_flow_statement_pdf(
        date_from: date,
        date_to: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            report = get_cash_flow_statement(
                connection,
                tenant_id=principal.tenant_id,
                date_from=date_from,
                date_to=date_to,
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

        if len(report["cash_accounts"]) > 500:
            raise HTTPException(
                status_code=422,
                detail="Cash-flow report exceeds the 500-account PDF limit; use the JSON endpoint",
            )

        return Response(
            content=render_cash_flow_statement_pdf(report),
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="cash-flow-statement-{date_from.isoformat()}-to-{date_to.isoformat()}.pdf"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/reports/accounting/cash-flow-statement.xlsx")
    def cash_flow_statement_xlsx(
        date_from: date,
        date_to: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            report = get_cash_flow_statement(
                connection,
                tenant_id=principal.tenant_id,
                date_from=date_from,
                date_to=date_to,
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

        if len(report["cash_accounts"]) > 500:
            raise HTTPException(
                status_code=422,
                detail="Cash-flow report exceeds the 500-account XLSX limit; use the JSON endpoint",
            )

        return Response(
            content=render_cash_flow_statement_xlsx(report),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="cash-flow-statement-{date_from.isoformat()}-to-{date_to.isoformat()}.xlsx"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/reports/accounting/cash-flow-statement.csv")
    def cash_flow_statement_csv(
        date_from: date,
        date_to: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            report = get_cash_flow_statement(
                connection,
                tenant_id=principal.tenant_id,
                date_from=date_from,
                date_to=date_to,
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

        if len(report["cash_accounts"]) > 500:
            raise HTTPException(
                status_code=422,
                detail="Cash-flow report exceeds the 500-account CSV limit; use the JSON endpoint",
            )

        output = StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow([
            "Record Type", "Account ID", "Account Code", "Account Name",
            "Currency", "Basis", "Date From", "Date To", "Opening Cash",
            "Operating Cash Flow", "Investing Cash Flow", "Financing Cash Flow",
            "Unclassified Cash Flow", "Unclassified Cash Movement",
            "Net Change in Cash", "Closing Cash", "Ledger Closing Cash",
            "Reconciliation Difference", "Is Reconciled",
            "Classification Complete",
        ])

        def safe_cell(value):
            if isinstance(value, str):
                probe = value.lstrip()
                if probe.startswith(("=", "+", "-", "@")):
                    return "'" + value
            return value

        for account in report["cash_accounts"]:
            writer.writerow(safe_cell(value) for value in [
                "CASH_ACCOUNT", account["account_id"], account["code"],
                account["name"], account["currency"], report["method"],
                report["date_from"], report["date_to"], "", "", "", "", "",
                "", "", "", "", "", "", "",
            ])

        for totals in report["currency_totals"]:
            writer.writerow(safe_cell(value) for value in [
                "CURRENCY_TOTAL", "", "", "", totals["currency"],
                report["method"], report["date_from"], report["date_to"],
                totals["opening_cash"], totals["operating_cash_flow"],
                totals["investing_cash_flow"], totals["financing_cash_flow"],
                totals["unclassified_cash_flow"],
                totals["unclassified_cash_movement"],
                totals["net_change_in_cash"], totals["closing_cash"],
                totals["ledger_closing_cash"],
                totals["reconciliation_difference"], totals["is_reconciled"],
                totals["classification_complete"],
            ])

        return Response(
            content=output.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="cash-flow-statement-{date_from.isoformat()}-to-{date_to.isoformat()}.csv"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/reports/accounting/cash-flow-statement")
    def cash_flow_statement(
        date_from: date,
        date_to: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            return _response(
                get_cash_flow_statement(
                    connection,
                    tenant_id=principal.tenant_id,
                    date_from=date_from,
                    date_to=date_to,
                )
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @router.get("/operator/ledger/journals")
    def journal_entries(
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
        date_from: date | None = None,
        date_to: date | None = None,
        status: str | None = Query(default=None),
        currency: str | None = Query(default=None, min_length=3, max_length=3),
        reference: str | None = Query(default=None, min_length=1, max_length=96),
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ):
        try:
            return _response(
                get_journal_entries(
                    connection,
                    tenant_id=principal.tenant_id,
                    date_from=date_from,
                    date_to=date_to,
                    status=status,
                    currency=currency,
                    reference=reference,
                    limit=limit,
                    offset=offset,
                )
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Tenant not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @router.get("/operator/ledger/journals/{journal_id}")
    def journal_entry_detail(
        journal_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            return _response(
                get_journal_entry(
                    connection, tenant_id=principal.tenant_id, journal_id=journal_id
                )
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Journal not found") from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @router.get("/operator/reports/accounting/accounts/{account_id}/ledger.pdf")
    def general_ledger_pdf(
        account_id: str,
        date_from: date,
        date_to: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            report = get_general_ledger(
                connection,
                tenant_id=principal.tenant_id,
                account_id=account_id,
                date_from=date_from,
                date_to=date_to,
                limit=500,
                offset=0,
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Account not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

        if report["total"] > 500:
            raise HTTPException(
                status_code=422,
                detail="General ledger exceeds the 500-line PDF limit; use the paginated JSON endpoint",
            )

        account = report["account"]
        return Response(
            content=render_general_ledger_pdf(report),
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="general-ledger-{account["account_id"]}-{date_from.isoformat()}-to-{date_to.isoformat()}.pdf"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/reports/accounting/accounts/{account_id}/ledger.csv")
    def general_ledger_csv(
        account_id: str,
        date_from: date,
        date_to: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            report = get_general_ledger(
                connection,
                tenant_id=principal.tenant_id,
                account_id=account_id,
                date_from=date_from,
                date_to=date_to,
                limit=500,
                offset=0,
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Account not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

        if report["total"] > 500:
            raise HTTPException(
                status_code=422,
                detail="General ledger exceeds the 500-line CSV limit; use the paginated JSON endpoint",
            )

        account = report["account"]
        output = StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow([
            "Record Type", "Account ID", "Account Code", "Account Name",
            "Account Type", "Currency", "Date From", "Date To", "Timezone",
            "Journal Entry ID", "Reference", "Description", "Effective At",
            "Journal Line ID", "Line Number", "Side", "Amount", "Memo",
            "Running Balance", "Opening Balance", "Closing Balance",
            "Total Lines",
        ])

        def safe_cell(value):
            if isinstance(value, str):
                probe = value.lstrip()
                if probe.startswith(("=", "+", "-", "@")):
                    return "'" + value
            return value

        writer.writerow(safe_cell(value) for value in [
            "REPORT", account["account_id"], account["code"], account["name"],
            account["account_type"], account["currency"], report["date_from"],
            report["date_to"], report["timezone"], "", "", "", "", "", "", "",
            "", "", "", report["opening_balance"], report["closing_balance"],
            report["total"],
        ])

        for item in report["items"]:
            writer.writerow(safe_cell(value) for value in [
                "TRANSACTION", account["account_id"], account["code"],
                account["name"], account["account_type"], account["currency"],
                report["date_from"], report["date_to"], report["timezone"],
                item["journal_entry_id"], item["reference"], item["description"],
                item["effective_at"], item["journal_line_id"],
                item["line_number"], item["side"], item["amount"], item["memo"],
                item["running_balance"], "", "", "",
            ])

        return Response(
            content=output.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="general-ledger-{account["account_id"]}-{date_from.isoformat()}-to-{date_to.isoformat()}.csv"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/reports/accounting/accounts/{account_id}/ledger.xlsx")
    def general_ledger_xlsx(
        account_id: str,
        date_from: date,
        date_to: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
    ):
        try:
            report = get_general_ledger(
                connection,
                tenant_id=principal.tenant_id,
                account_id=account_id,
                date_from=date_from,
                date_to=date_to,
                limit=500,
                offset=0,
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Account not found") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

        if report["total"] > 500:
            raise HTTPException(
                status_code=422,
                detail="General ledger exceeds the 500-line XLSX limit; use the paginated JSON endpoint",
            )

        account = report["account"]
        return Response(
            content=render_general_ledger_xlsx(report),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="general-ledger-{account["account_id"]}-{date_from.isoformat()}-to-{date_to.isoformat()}.xlsx"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/operator/reports/accounting/accounts/{account_id}/ledger")
    def general_ledger(
        account_id: str,
        date_from: date,
        date_to: date,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = billing_read_injection,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ):
        try:
            return _response(
                get_general_ledger(
                    connection,
                    tenant_id=principal.tenant_id,
                    account_id=account_id,
                    date_from=date_from,
                    date_to=date_to,
                    limit=limit,
                    offset=offset,
                )
            )
        except LookupError:
            raise HTTPException(status_code=404, detail="Account not found") from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    return router
