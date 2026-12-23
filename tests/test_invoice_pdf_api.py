from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from isp_radius.api.invoices import create_invoice_router
from isp_radius.security.operator_auth import OperatorPrincipal


@pytest.fixture
def invoice_api(monkeypatch):
    tenant_id = str(uuid4())
    invoice_id = str(uuid4())
    principal = OperatorPrincipal(
        user_id=str(uuid4()),
        email="billing@example.test",
        tenant_id=tenant_id,
        role="billing",
        session_id=str(uuid4()),
        csrf_token_hash="csrf-hash",
    )
    invoice = {
        "id": invoice_id,
        "subscriber_id": str(uuid4()),
        "invoice_number": "INV-2026-000001",
        "status": "issued",
        "currency": "BDT",
        "customer_name": "Customer One",
        "customer_username": "customer-01",
        "issue_date": date(2026, 12, 1),
        "due_date": date(2026, 12, 10),
        "service_period_start": date(2026, 12, 1),
        "service_period_end": date(2026, 12, 31),
        "subtotal": Decimal("1250.0000"),
        "discount_total": Decimal("50.0000"),
        "tax_total": Decimal("0.0000"),
        "total": Decimal("1200.0000"),
        "lines": [],
        "voided_at": None,
        "void_reason": None,
    }
    calls = []

    def get_invoice(connection, *, tenant_id: str, invoice_id: str):
        calls.append((tenant_id, invoice_id))
        if tenant_id != principal.tenant_id or invoice_id != invoice["id"]:
            raise LookupError("not found")
        return invoice

    monkeypatch.setattr("isp_radius.api.invoices.get_invoice", get_invoice)
    app = FastAPI()
    app.include_router(
        create_invoice_router(
            database_dependency=lambda: object(),
            require_permission=lambda _permission: lambda: principal,
            csrf_guard=lambda *_args: None,
            origin_guard=lambda *_args: None,
        )
    )
    return TestClient(app), principal, invoice, calls


def test_invoice_pdf_endpoint_returns_attachment_and_uses_session_tenant(invoice_api):
    client, principal, invoice, calls = invoice_api

    response = client.get(f"/operator/invoices/{invoice['id']}/pdf")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"] == (
        'attachment; filename="invoice-INV-2026-000001.pdf"'
    )
    assert response.content.startswith(b"%PDF-")
    assert calls == [(principal.tenant_id, invoice["id"])]


def test_invoice_pdf_endpoint_rejects_drafts(invoice_api):
    client, _principal, invoice, _calls = invoice_api
    invoice["status"] = "draft"

    response = client.get(f"/operator/invoices/{invoice['id']}/pdf")

    assert response.status_code == 409


def test_invoice_pdf_endpoint_hides_cross_tenant_invoice(invoice_api):
    client, _principal, _invoice, _calls = invoice_api

    response = client.get(f"/operator/invoices/{uuid4()}/pdf")

    assert response.status_code == 404


def test_invoice_pdf_endpoint_exports_voided_invoice_snapshot(invoice_api):
    client, principal, invoice, calls = invoice_api
    invoice.update({
        "status": "void",
        "voided_at": date(2026, 12, 2),
        "void_reason": "Issued in error before settlement",
    })

    response = client.get(f"/operator/invoices/{invoice['id']}/pdf")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF-")
    assert calls == [(principal.tenant_id, invoice["id"])]


def test_invoice_detail_endpoint_returns_stored_snapshot(invoice_api):
    client, principal, invoice, calls = invoice_api
    invoice["lines"] = [{
        "id": str(uuid4()),
        "line_number": 1,
        "description": "Monthly broadband service",
        "quantity": Decimal("1.0000"),
        "unit_price": Decimal("1250.0000"),
        "discount_amount": Decimal("50.0000"),
        "tax_rate": Decimal("0"),
        "tax_amount": Decimal("0.0000"),
        "line_total": Decimal("1200.0000"),
        "currency": "BDT",
    }]

    response = client.get(f"/operator/invoices/{invoice['id']}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["id"] == invoice["id"]
    assert payload["subscriber_id"] == invoice["subscriber_id"]
    assert payload["lines"][0]["description"] == "Monthly broadband service"
    assert payload["total"] == "1200.0000"
    assert calls == [(principal.tenant_id, invoice["id"])]
