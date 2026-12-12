from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from isp_radius.api.credit_notes import create_credit_note_router
from isp_radius.security.operator_auth import OperatorPrincipal


def test_credit_note_pdf_endpoint_is_tenant_scoped_and_returns_attachment(monkeypatch):
    tenant_id = str(uuid4())
    note_id = str(uuid4())
    invoice_id = str(uuid4())
    principal = OperatorPrincipal(
        user_id=str(uuid4()), email="billing@example.test",
        tenant_id=tenant_id, role="billing", session_id=str(uuid4()),
        csrf_token_hash="csrf-hash",
    )
    note = {
        "id": note_id, "invoice_id": invoice_id,
        "credit_note_number": "CN-2026-000001",
        "amount": Decimal("250.0000"), "currency": "BDT",
        "reason": "Service adjustment",
        "issued_at": datetime(2026, 12, 12, tzinfo=UTC),
    }
    invoice = {
        "invoice_number": "INV-2026-000001",
        "customer_name": "Customer One",
        "customer_username": "customer-01",
    }
    calls = []

    def get_note(connection, *, tenant_id: str, credit_note_id: str):
        calls.append(("note", tenant_id, credit_note_id))
        if tenant_id != principal.tenant_id or credit_note_id != note_id:
            raise LookupError("not found")
        return note

    def get_invoice(connection, *, tenant_id: str, invoice_id: str):
        calls.append(("invoice", tenant_id, invoice_id))
        if tenant_id != principal.tenant_id or invoice_id != note["invoice_id"]:
            raise LookupError("not found")
        return invoice

    monkeypatch.setattr("isp_radius.api.credit_notes.get_credit_note", get_note)
    monkeypatch.setattr("isp_radius.api.credit_notes.get_invoice", get_invoice)
    app = FastAPI()
    app.include_router(
        create_credit_note_router(
            database_dependency=lambda: object(),
            require_permission=lambda _permission: lambda: principal,
            csrf_guard=lambda *_args: None,
            origin_guard=lambda *_args: None,
        )
    )
    response = TestClient(app).get(f"/operator/credit-notes/{note_id}/pdf")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"] == (
        'attachment; filename="credit-note-CN-2026-000001.pdf"'
    )
    assert response.content.startswith(b"%PDF-")
    assert calls == [
        ("note", tenant_id, note_id),
        ("invoice", tenant_id, invoice_id),
    ]


def test_credit_note_pdf_endpoint_hides_cross_tenant_note(monkeypatch):
    principal = OperatorPrincipal(
        user_id=str(uuid4()), email="billing@example.test",
        tenant_id=str(uuid4()), role="billing", session_id=str(uuid4()),
        csrf_token_hash="csrf-hash",
    )

    def get_note(*_args, **_kwargs):
        raise LookupError("not found")

    monkeypatch.setattr("isp_radius.api.credit_notes.get_credit_note", get_note)
    app = FastAPI()
    app.include_router(
        create_credit_note_router(
            database_dependency=lambda: object(),
            require_permission=lambda _permission: lambda: principal,
            csrf_guard=lambda *_args: None,
            origin_guard=lambda *_args: None,
        )
    )
    response = TestClient(app).get(f"/operator/credit-notes/{uuid4()}/pdf")
    assert response.status_code == 404
