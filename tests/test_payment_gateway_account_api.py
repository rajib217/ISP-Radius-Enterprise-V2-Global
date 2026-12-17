import pytest
from fastapi import HTTPException

from isp_radius.api.payment_gateway_accounts import _payload


def test_gateway_credential_payload_rejects_duplicate_json_keys():
    with pytest.raises(HTTPException) as error:
        _payload(
            b'{"provider":"testgateway","provider":"othergateway",'
            b'"account_key":"tenant-a-merchant","credentials":{"secret_key":"x"}}'
        )
    assert error.value.status_code == 400


def test_gateway_credential_payload_rejects_oversized_body():
    with pytest.raises(HTTPException) as error:
        _payload(b" " * 20_001)
    assert error.value.status_code == 413


def test_gateway_credential_payload_requires_an_object():
    with pytest.raises(HTTPException) as error:
        _payload(b'["not","an","object"]')
    assert error.value.status_code == 400


def test_gateway_credential_payload_accepts_expected_shape():
    payload = _payload(
        b'{"provider":"testgateway","account_key":"tenant-a-merchant",'
        b'"credentials":{"merchant_id":"merchant-1","secret_key":"secret"}}'
    )
    assert payload["provider"] == "testgateway"
    assert payload["account_key"] == "tenant-a-merchant"
    assert payload["credentials"]["merchant_id"] == "merchant-1"
