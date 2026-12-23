from contextlib import nullcontext
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from isp_radius.api.subscriber_portal_documents import (
    create_subscriber_portal_document_router,
)


class FakeConnection:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.statements = []

    def transaction(self):
        return nullcontext()

    def execute(self, query, params=()):
        self.statements.append((query, params))
        if "COUNT(*)" in query:
            return FakeCursor((0,))
        if "subscriber_portal_audit_events" in query:
            return FakeCursor(None)
        return FakeCursor(self.rows.pop(0) if self.rows else None)


class FakeCursor:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.row if isinstance(self.row, list) else []


def _client(connection):
    session = {
        "session_id": str(uuid4()),
        "tenant_id": str(uuid4()),
        "subscriber_id": str(uuid4()),
        "identity_id": str(uuid4()),
    }

    def database_dependency():
        yield connection

    def session_dependency():
        return session

    app = FastAPI()
    app.include_router(
        create_subscriber_portal_document_router(
            database_dependency=database_dependency,
            session_dependency=session_dependency,
        )
    )
    return TestClient(app), session


def test_invoice_list_is_scoped_to_session_tenant_and_subscriber():
    connection = FakeConnection()
    client, session = _client(connection)
    response = client.get("/subscriber-portal/invoices")
    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0, "limit": 25, "offset": 0}
    count_query, count_params = connection.statements[0]
    list_query, list_params = connection.statements[1]
    assert "tenant_id = %s AND subscriber_id = %s" in count_query
    assert "status IN ('issued', 'void')" in count_query
    assert count_params == (session["tenant_id"], session["subscriber_id"])
    assert "tenant_id = %s AND subscriber_id = %s" in list_query
    assert list_params[:2] == (session["tenant_id"], session["subscriber_id"])
    assert connection.statements[-1][1][1:3] == (
        session["tenant_id"], session["subscriber_id"],
    )


def test_invoice_detail_hides_cross_subscriber_and_draft_records():
    connection = FakeConnection(rows=[None])
    client, _session = _client(connection)
    response = client.get(f"/subscriber-portal/invoices/{uuid4()}")
    assert response.status_code == 404
    query, params = connection.statements[0]
    assert "tenant_id = %s AND subscriber_id = %s AND id = %s" in query
    assert "status IN ('issued', 'void')" in query
    assert params[0] != "" and len(params) == 3


def test_receipt_detail_hides_cross_subscriber_records():
    connection = FakeConnection(rows=[None])
    client, _session = _client(connection)
    response = client.get(f"/subscriber-portal/receipts/{uuid4()}")
    assert response.status_code == 404
    query, params = connection.statements[0]
    assert "tenant_id = %s AND subscriber_id = %s AND id = %s" in query
    assert len(params) == 3


def test_pdf_routes_return_private_no_store_downloads(monkeypatch):
    invoice_id, receipt_id = str(uuid4()), str(uuid4())
    invoice_row = (
        invoice_id, str(uuid4()), "INV-2026-000001", "issued", "BDT",
        "Subscriber", "subscriber-01", None, None, None, None,
        100, 0, 0, 100, None, None, str(uuid4()), None, None, None, None,
    )
    receipt_row = (
        receipt_id, "RCP-2026-000001", "payment", str(uuid4()), None,
        str(uuid4()), 100, "BDT", "cash", None, None, "PAY-01", "Payment",
        "Subscriber", "subscriber-01", None, None, None, None, str(uuid4()), None,
    )
    connection = FakeConnection(rows=[invoice_row, [], receipt_row])
    client, _session = _client(connection)
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_documents.render_invoice_pdf",
        lambda _invoice: b"%PDF-invoice",
    )
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_documents.render_receipt_pdf",
        lambda _receipt: b"%PDF-receipt",
    )
    invoice_response = client.get(f"/subscriber-portal/invoices/{invoice_id}/pdf")
    receipt_response = client.get(f"/subscriber-portal/receipts/{receipt_id}/pdf")
    assert invoice_response.status_code == 200
    assert invoice_response.content == b"%PDF-invoice"
    assert invoice_response.headers["cache-control"] == "no-store"
    assert invoice_response.headers["x-content-type-options"] == "nosniff"
    assert invoice_response.headers["content-disposition"].endswith(
        'filename="invoice-INV-2026-000001.pdf"'
    )
    assert receipt_response.status_code == 200
    assert receipt_response.content == b"%PDF-receipt"
    assert receipt_response.headers["cache-control"] == "no-store"
    assert receipt_response.headers["x-content-type-options"] == "nosniff"
