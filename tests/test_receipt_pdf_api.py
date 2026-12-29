from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from isp_radius.api.receipts import create_receipt_router
from isp_radius.security.operator_auth import OperatorPrincipal


@pytest.fixture
def receipt_api(monkeypatch):
    tenant_id = str(uuid4())
    receipt_id = str(uuid4())
    principal = OperatorPrincipal(
        user_id=str(uuid4()),
        email="billing@example.test",
        tenant_id=tenant_id,
        role="billing",
        session_id=str(uuid4()),
        csrf_token_hash="csrf-hash",
    )
    receipt = {
        "id": receipt_id,
        "receipt_number": "RCP-2026-000001",
        "source_type": "payment",
        "amount": Decimal("1250.50"),
        "currency": "BDT",
        "channel": "bank_transfer",
        "provider": None,
        "external_transaction_id": None,
        "source_reference": "INV-2026-001",
        "source_reason": "Monthly subscription",
        "subscriber_name_snapshot": "Customer One",
        "subscriber_username_snapshot": "customer-01",
        "payer_name_snapshot": None,
        "source_occurred_at": datetime(2026, 12, 10, 9, 30, tzinfo=UTC),
        "issued_at": datetime(2026, 12, 10, 9, 31, tzinfo=UTC),
        "issued_by": principal.user_id,
        "journal_entry_id": str(uuid4()),
    }
    calls = []

    def get_receipt(connection, *, tenant_id: str, receipt_id: str):
        calls.append((tenant_id, receipt_id))
        if tenant_id != principal.tenant_id or receipt_id != receipt["id"]:
            raise LookupError("not found")
        return receipt

    monkeypatch.setattr("isp_radius.api.receipts.get_receipt", get_receipt)
    app = FastAPI()
    app.include_router(
        create_receipt_router(
            database_dependency=lambda: object(),
            require_permission=lambda _permission: lambda: principal,
            csrf_guard=lambda *_args: None,
            origin_guard=lambda *_args: None,
        )
    )
    return TestClient(app), principal, receipt, calls


def test_receipt_pdf_endpoint_returns_pdf_and_uses_session_tenant(receipt_api):
    client, principal, receipt, calls = receipt_api

    response = client.get(f"/operator/receipts/{receipt['id']}/pdf")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"] == (
        'inline; filename="receipt-RCP-2026-000001.pdf"'
    )
    assert response.content.startswith(b"%PDF-")
    assert calls == [(principal.tenant_id, receipt["id"])]


def test_receipt_pdf_endpoint_does_not_disclose_cross_tenant_receipts(receipt_api):
    client, _principal, _receipt, _calls = receipt_api
    response = client.get(f"/operator/receipts/{uuid4()}/pdf")

    assert response.status_code == 404
    assert response.json() == {"detail": "Receipt not found"}


def test_payment_receipt_read_uses_session_tenant(receipt_api, monkeypatch):
    client, principal, receipt, _calls = receipt_api
    calls = []
    payment_id = str(uuid4())

    def get_payment_receipt(connection, *, tenant_id: str, payment_id: str):
        calls.append((tenant_id, payment_id))
        if tenant_id != principal.tenant_id or payment_id != expected_payment_id:
            raise LookupError("not found")
        return {**receipt, "payment_id": payment_id}

    expected_payment_id = payment_id
    monkeypatch.setattr("isp_radius.api.receipts.get_payment_receipt", get_payment_receipt)
    response = client.get(f"/operator/payments/{payment_id}/receipt")

    assert response.status_code == 200
    assert response.json()["receipt_number"] == receipt["receipt_number"]
    assert calls == [(principal.tenant_id, payment_id)]


def test_refund_receipt_read_uses_session_tenant(receipt_api, monkeypatch):
    client, principal, receipt, _calls = receipt_api
    calls = []

    def get_refund_receipt(connection, *, tenant_id: str, refund_id: str):
        calls.append((tenant_id, refund_id))
        return {**receipt, "source_type": "refund", "refund_id": refund_id}

    monkeypatch.setattr("isp_radius.api.receipts.get_refund_receipt", get_refund_receipt)
    refund_id = str(uuid4())
    response = client.get(f"/operator/refunds/{refund_id}/receipt")

    assert response.status_code == 200
    assert response.json()["source_type"] == "refund"
    assert response.json()["refund_id"] == refund_id
    assert calls == [(principal.tenant_id, refund_id)]
