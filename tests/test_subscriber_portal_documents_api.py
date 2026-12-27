import json

import pytest
from contextlib import nullcontext
from decimal import Decimal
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
    assert json.loads(connection.statements[-1][1][8]) == {
        "outcome": "returned", "result_count": 0,
    }


def test_invoice_detail_hides_cross_subscriber_and_draft_records():
    connection = FakeConnection(rows=[None])
    client, _session = _client(connection)
    response = client.get(f"/subscriber-portal/invoices/{uuid4()}")
    assert response.status_code == 404
    query, params = connection.statements[0]
    assert "tenant_id = %s AND subscriber_id = %s AND id = %s" in query
    assert "status IN ('issued', 'void')" in query
    assert params[0] != "" and len(params) == 3
    audit_query, audit_params = connection.statements[-1]
    assert "INSERT INTO subscriber_portal_audit_events" in audit_query
    assert audit_params[1:5] == (
        _session["tenant_id"],
        _session["subscriber_id"],
        _session["identity_id"],
        "subscriber_portal.invoice.read",
    )


def test_receipt_detail_hides_cross_subscriber_records():
    connection = FakeConnection(rows=[None])
    client, _session = _client(connection)
    response = client.get(f"/subscriber-portal/receipts/{uuid4()}")
    assert response.status_code == 404
    query, params = connection.statements[0]
    assert "tenant_id = %s AND subscriber_id = %s AND id = %s" in query
    assert len(params) == 3
    audit_query, audit_params = connection.statements[-1]
    assert "INSERT INTO subscriber_portal_audit_events" in audit_query
    assert audit_params[1:5] == (
        _session["tenant_id"],
        _session["subscriber_id"],
        _session["identity_id"],
        "subscriber_portal.receipt.read",
    )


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
    assert invoice_response.headers["content-type"] == "application/pdf"
    assert invoice_response.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert invoice_response.headers["content-disposition"].endswith(
        'filename="invoice-INV-2026-000001.pdf"'
    )
    assert receipt_response.status_code == 200
    assert receipt_response.content == b"%PDF-receipt"
    assert receipt_response.headers["cache-control"] == "no-store"
    assert receipt_response.headers["x-content-type-options"] == "nosniff"
    assert receipt_response.headers["content-type"] == "application/pdf"
    assert receipt_response.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert receipt_response.headers["content-disposition"].endswith(
        'filename="receipt-RCP-2026-000001.pdf"'
    )

def test_invoice_detail_returns_subscriber_scoped_line_items_and_totals():
    invoice_id = str(uuid4())
    invoice_row = (
        invoice_id, str(uuid4()), "INV-2026-000042", "issued", "BDT",
        "Subscriber Name", "subscriber-042", None, None, None, None,
        Decimal(100), Decimal(10), Decimal(5), Decimal(95),
        None, None, str(uuid4()), None, None, None, None,
    )
    line_row = (
        str(uuid4()), 1, "Monthly internet plan", "HOME-50", "Home 50 Mbps",
        1, Decimal(100), Decimal(10), Decimal(5),
        Decimal(5), Decimal(95), "BDT",
    )
    connection = FakeConnection(rows=[invoice_row, [line_row]])
    client, session = _client(connection)

    response = client.get(f"/subscriber-portal/invoices/{invoice_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["invoice_number"] == "INV-2026-000042"
    assert body["customer_name"] == "Subscriber Name"
    assert body["subtotal"] == "100"
    assert body["discount_total"] == "10"
    assert body["tax_total"] == "5"
    assert body["total"] == "95"
    assert body["lines"] == [{
        "id": line_row[0],
        "line_number": 1,
        "description": "Monthly internet plan",
        "plan_code": "HOME-50",
        "plan_name": "Home 50 Mbps",
        "quantity": 1,
        "unit_price": "100",
        "discount_amount": "10",
        "tax_rate": "5",
        "tax_amount": "5",
        "line_total": "95",
        "currency": "BDT",
    }]
    assert connection.statements[-1][1][1:3] == (
        session["tenant_id"], session["subscriber_id"],
    )
    assert json.loads(connection.statements[-1][1][8]) == {"outcome": "returned"}


def test_receipt_detail_returns_payment_metadata_without_other_subscriber_data():
    receipt_id = str(uuid4())
    receipt_row = (
        receipt_id, "RCP-2026-000042", "payment", str(uuid4()), None,
        str(uuid4()), Decimal(95), "BDT", "mobile_money", "bkash", "TXN-042",
        "PAY-042", "Monthly invoice payment", "Subscriber Name",
        "subscriber-042", "Payer Name", None, None, str(uuid4()), str(uuid4()), None,
    )
    connection = FakeConnection(rows=[receipt_row])
    client, session = _client(connection)

    response = client.get(f"/subscriber-portal/receipts/{receipt_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["receipt_number"] == "RCP-2026-000042"
    assert body["amount"] == "95"
    assert body["channel"] == "mobile_money"
    assert body["provider"] == "bkash"
    assert body["external_transaction_id"] == "TXN-042"
    assert body["source_reference"] == "PAY-042"
    assert body["payer_name_snapshot"] == "Payer Name"
    assert body["subscriber_name_snapshot"] == "Subscriber Name"
    assert connection.statements[-1][1][1:3] == (
        session["tenant_id"], session["subscriber_id"],
    )
    assert json.loads(connection.statements[-1][1][8]) == {"outcome": "returned"}


def test_document_lists_enforce_pagination_bounds():
    client, _session = _client(FakeConnection())

    too_large = client.get("/subscriber-portal/invoices?limit=101")
    negative_offset = client.get("/subscriber-portal/receipts?offset=-1")

    assert too_large.status_code == 422
    assert negative_offset.status_code == 422



def test_draft_invoice_pdf_is_not_disclosed_or_rendered(monkeypatch):
    invoice_id = str(uuid4())
    draft_invoice = (
        invoice_id, str(uuid4()), "INV-DRAFT-000001", "draft", "BDT",
        "Subscriber", "subscriber-draft", None, None, None, None,
        100, 0, 0, 100, None, None, str(uuid4()), None, None, None, None,
    )
    connection = FakeConnection(rows=[draft_invoice])
    client, session = _client(connection)
    rendered = []
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_documents.render_invoice_pdf",
        lambda invoice: rendered.append(invoice) or b"%PDF-should-not-render",
    )

    response = client.get(f"/subscriber-portal/invoices/{invoice_id}/pdf")

    assert response.status_code == 404
    assert response.json() == {"detail": "Invoice not found"}
    assert rendered == []
    query, params = connection.statements[0]
    assert "tenant_id = %s AND subscriber_id = %s AND id = %s" in query
    assert params == (session["tenant_id"], session["subscriber_id"], invoice_id)
    audit_params = connection.statements[-1][1]
    assert json.loads(audit_params[8]) == {"outcome": "not_found"}



def test_invoice_list_audit_records_session_and_request_metadata():
    connection = FakeConnection()
    client, session = _client(connection)

    response = client.get(
        "/subscriber-portal/invoices",
        headers={
            "User-Agent": "subscriber-portal-test",
            "X-Request-ID": "request-portal-001",
        },
    )

    assert response.status_code == 200
    audit_query, audit_params = connection.statements[-1]
    assert "INSERT INTO subscriber_portal_audit_events" in audit_query
    assert audit_params[1:5] == (
        session["tenant_id"],
        session["subscriber_id"],
        session["identity_id"],
        "subscriber_portal.invoice.list",
    )
    assert audit_params[5] is None
    assert audit_params[6] == "subscriber-portal-test"
    assert audit_params[7] == "request-portal-001"


def test_receipt_pdf_audit_is_written_before_download(monkeypatch):
    receipt_id = str(uuid4())
    receipt_row = (
        receipt_id, "RCP-2026-000099", "payment", str(uuid4()), None,
        str(uuid4()), 100, "BDT", "cash", None, None, "PAY-99", "Payment",
        "Subscriber", "subscriber-99", None, None, None, None, str(uuid4()), None,
    )
    connection = FakeConnection(rows=[receipt_row])
    client, session = _client(connection)
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_documents.render_receipt_pdf",
        lambda _receipt: b"%PDF-audited",
    )

    response = client.get(
        f"/subscriber-portal/receipts/{receipt_id}/pdf",
        headers={"X-Request-ID": "receipt-pdf-audit"},
    )

    assert response.status_code == 200
    audit_query, audit_params = connection.statements[-1]
    assert "INSERT INTO subscriber_portal_audit_events" in audit_query
    assert audit_params[1:5] == (
        session["tenant_id"],
        session["subscriber_id"],
        session["identity_id"],
        "subscriber_portal.receipt.pdf",
    )
    assert audit_params[7] == "receipt-pdf-audit"


def test_receipt_list_audit_records_request_context():
    connection = FakeConnection()
    client, session = _client(connection)

    response = client.get(
        "/subscriber-portal/receipts",
        headers={"User-Agent": "receipt-list-agent", "X-Request-ID": "receipt-list-001"},
    )

    assert response.status_code == 200
    audit_query, audit_params = connection.statements[-1]
    assert "INSERT INTO subscriber_portal_audit_events" in audit_query
    assert audit_params[1:5] == (
        session["tenant_id"],
        session["subscriber_id"],
        session["identity_id"],
        "subscriber_portal.receipt.list",
    )
    assert audit_params[6:8] == ("receipt-list-agent", "receipt-list-001")
    assert json.loads(audit_params[8]) == {"outcome": "returned", "result_count": 0}


def test_invoice_detail_audit_records_read_action():
    invoice_id = str(uuid4())
    invoice_row = (
        invoice_id, str(uuid4()), "INV-2026-000051", "issued", "BDT",
        "Subscriber", "subscriber-051", None, None, None, None,
        100, 0, 0, 100, None, None, str(uuid4()), None, None, None, None,
    )
    connection = FakeConnection(rows=[invoice_row, []])
    client, session = _client(connection)

    response = client.get(
        f"/subscriber-portal/invoices/{invoice_id}",
        headers={"X-Request-ID": "invoice-read-051"},
    )

    assert response.status_code == 200
    audit_query, audit_params = connection.statements[-1]
    assert "INSERT INTO subscriber_portal_audit_events" in audit_query
    assert audit_params[1:5] == (
        session["tenant_id"],
        session["subscriber_id"],
        session["identity_id"],
        "subscriber_portal.invoice.read",
    )
    assert audit_params[7] == "invoice-read-051"


def test_receipt_detail_audit_records_read_action():
    receipt_id = str(uuid4())
    receipt_row = (
        receipt_id, "RCP-2026-000051", "payment", str(uuid4()), None,
        str(uuid4()), 100, "BDT", "cash", None, None, "PAY-051", "Payment",
        "Subscriber", "subscriber-051", None, None, None, None, str(uuid4()), None,
    )
    connection = FakeConnection(rows=[receipt_row])
    client, session = _client(connection)

    response = client.get(
        f"/subscriber-portal/receipts/{receipt_id}",
        headers={"X-Request-ID": "receipt-read-051"},
    )

    assert response.status_code == 200
    audit_query, audit_params = connection.statements[-1]
    assert "INSERT INTO subscriber_portal_audit_events" in audit_query
    assert audit_params[1:5] == (
        session["tenant_id"],
        session["subscriber_id"],
        session["identity_id"],
        "subscriber_portal.receipt.read",
    )
    assert audit_params[7] == "receipt-read-051"


def test_invoice_pdf_audit_is_written_before_download(monkeypatch):
    invoice_id = str(uuid4())
    invoice_row = (
        invoice_id, str(uuid4()), "INV-2026-000099", "issued", "BDT",
        "Subscriber", "subscriber-99", None, None, None, None,
        100, 0, 0, 100, None, None, str(uuid4()), None, None, None, None,
    )
    connection = FakeConnection(rows=[invoice_row, []])
    client, session = _client(connection)
    monkeypatch.setattr(
        "isp_radius.api.subscriber_portal_documents.render_invoice_pdf",
        lambda _invoice: b"%PDF-audited-invoice",
    )

    response = client.get(
        f"/subscriber-portal/invoices/{invoice_id}/pdf",
        headers={"X-Request-ID": "invoice-pdf-audit"},
    )

    assert response.status_code == 200
    assert response.content == b"%PDF-audited-invoice"
    audit_query, audit_params = connection.statements[-1]
    assert "INSERT INTO subscriber_portal_audit_events" in audit_query
    assert audit_params[1:5] == (
        session["tenant_id"],
        session["subscriber_id"],
        session["identity_id"],
        "subscriber_portal.invoice.pdf",
    )
    assert audit_params[7] == "invoice-pdf-audit"


def test_missing_invoice_and_receipt_pdf_lookups_are_audited():
    connection = FakeConnection(rows=[None, None])
    client, session = _client(connection)

    invoice_response = client.get(
        f"/subscriber-portal/invoices/{uuid4()}/pdf",
        headers={"X-Request-ID": "missing-invoice-pdf"},
    )
    receipt_response = client.get(
        f"/subscriber-portal/receipts/{uuid4()}/pdf",
        headers={"X-Request-ID": "missing-receipt-pdf"},
    )

    assert invoice_response.status_code == 404
    assert receipt_response.status_code == 404
    audit_events = [
        params for query, params in connection.statements
        if "INSERT INTO subscriber_portal_audit_events" in query
    ]
    assert [event[4] for event in audit_events] == [
        "subscriber_portal.invoice.pdf",
        "subscriber_portal.receipt.pdf",
    ]
    assert [event[7] for event in audit_events] == [
        "missing-invoice-pdf",
        "missing-receipt-pdf",
    ]
    assert all(event[1:4] == (
        session["tenant_id"], session["subscriber_id"], session["identity_id"],
    ) for event in audit_events)
    assert [json.loads(event[8]) for event in audit_events] == [
        {"outcome": "not_found"},
        {"outcome": "not_found"},
    ]


@pytest.mark.parametrize(
    "request_id",
    [
        "request id with spaces",
        "x" * 129,
        "",
    ],
)
def test_document_audit_discards_malformed_request_id_header(request_id):
    connection = FakeConnection()
    client, _session = _client(connection)

    response = client.get(
        "/subscriber-portal/invoices",
        headers={"X-Request-ID": request_id},
    )

    assert response.status_code == 200
    assert connection.statements[-1][1][7] is None



def test_document_audit_discards_non_ascii_request_id_header():
    from starlette.requests import Request

    from isp_radius.api.subscriber_portal_documents import _audit_correlation_id

    request = Request({
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "headers": [(b"x-request-id", b"caf\\xe9-request")],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    })

    assert _audit_correlation_id(request) is None


def test_document_audit_preserves_valid_request_id_header():
    connection = FakeConnection()
    client, _session = _client(connection)

    response = client.get(
        "/subscriber-portal/invoices",
        headers={"X-Request-ID": "portal.request_01:trace-7"},
    )

    assert response.status_code == 200
    assert connection.statements[-1][1][7] == "portal.request_01:trace-7"


def test_document_audit_discards_scoped_ipv6_client_address():
    from starlette.requests import Request

    from isp_radius.api.subscriber_portal_documents import _audit_remote_ip

    request = Request({
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "headers": [],
        "client": ("fe80::1%eth0", 12345),
        "server": ("testserver", 80),
    })

    assert _audit_remote_ip(request) is None
