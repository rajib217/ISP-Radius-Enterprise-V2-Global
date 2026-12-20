
import pytest

from isp_radius.billing.sslcommerz import (
    SSLCommerzCredentials,
    SSLCommerzError,
    SSLCommerzTransactionQuery,
    SSLCommerzV4Client,
)


def _client():
    return SSLCommerzV4Client(
        SSLCommerzCredentials(
            store_id="test-store",
            store_passwd="test-password",
            environment="sandbox",
        )
    )


def test_transaction_query_parses_authoritative_valid_record():
    client = _client()
    client._request = lambda url, method, data=None: (
        b'{"APIConnect":"DONE","no_of_trans_found":"1","element":['
        b'{"tran_id":"ISP-ORDER-123","status":"VALID","val_id":"validation-123"}]}'
    )

    records = client.query_transaction(transaction_id="ISP-ORDER-123")

    assert records == [
        SSLCommerzTransactionQuery(
            transaction_id="ISP-ORDER-123",
            status="VALID",
            validation_id="validation-123",
        )
    ]


def test_transaction_query_returns_empty_when_provider_has_no_match():
    client = _client()
    client._request = lambda url, method, data=None: (
        b'{"APIConnect":"DONE","no_of_trans_found":0,"element":[]}'
    )

    assert client.query_transaction(transaction_id="ISP-ORDER-123") == []


@pytest.mark.parametrize(
    "body",
    [
        b'{"APIConnect":"FAILED","no_of_trans_found":0,"element":[]}',
        b'{"APIConnect":"DONE","no_of_trans_found":2,"element":[]}',
        (\n            b'{"APIConnect":"DONE","no_of_trans_found":1,"element":['\n            b'{"tran_id":"OTHER-ORDER","status":"VALID","val_id":"validation-123"}]}',\n        ),
        (\n            b'{"APIConnect":"DONE","no_of_trans_found":1,"element":['\n            b'{"tran_id":"ISP-ORDER-123","status":"VALID","val_id":""}]}',\n        ),
        (\n            b'{"APIConnect":"DONE","no_of_trans_found":1,"element":['\n            b'{"tran_id":"ISP-ORDER-123","status":"SUCCESS"}]}',\n        ),
    ],
)
def test_transaction_query_rejects_ambiguous_or_untrusted_records(body):
    client = _client()
    client._request = lambda url, method, data=None: body

    with pytest.raises(SSLCommerzError):
        client.query_transaction(transaction_id="ISP-ORDER-123")


def test_transaction_query_rejects_invalid_transaction_reference():
    client = _client()

    with pytest.raises(SSLCommerzError):
        client.query_transaction(transaction_id="../other-merchant")
