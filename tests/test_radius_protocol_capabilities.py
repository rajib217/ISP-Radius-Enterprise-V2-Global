import json
from pathlib import Path

from fastapi.testclient import TestClient

from isp_radius.aaa.protocol_capabilities import (
    PROTOCOL_CAPABILITY_VERSION,
    get_protocol_capabilities,
)
from isp_radius.api.app import app

FIXTURE_PATH = (
    Path(__file__).parent / "fixtures" / "radius_protocol_requests" / "v1.json"
)


def test_capability_contract_is_versioned_and_pap_only():
    contract = get_protocol_capabilities()

    assert contract["contract_version"] == PROTOCOL_CAPABILITY_VERSION == "1.0.0"
    methods = {method["id"]: method for method in contract["methods"]}
    assert set(methods) == {"pap", "chap", "mschapv2", "eap"}
    assert methods["pap"]["status"] == "supported"
    assert methods["pap"]["production_enabled"] is True
    for method_id in {"chap", "mschapv2", "eap"}:
        assert methods[method_id]["status"] == "unsupported"
        assert methods[method_id]["production_enabled"] is False


def test_capability_contract_returns_an_independent_snapshot():
    first = get_protocol_capabilities()
    first["methods"][0]["production_enabled"] = False

    second = get_protocol_capabilities()

    assert second["methods"][0]["production_enabled"] is True


def test_protocol_request_fixtures_match_the_versioned_contract():
    contract = get_protocol_capabilities()
    fixture_document = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

    assert fixture_document["contract_version"] == contract["contract_version"]
    capabilities = {method["id"]: method for method in contract["methods"]}
    fixtures = fixture_document["fixtures"]
    assert {fixture["method"] for fixture in fixtures} == set(capabilities)

    for fixture in fixtures:
        capability = capabilities[fixture["method"]]
        assert fixture["expected_supported"] is capability["production_enabled"]
        assert set(capability["required_request_attributes"]).issubset(
            fixture["attributes"]
        )


def test_radius_capabilities_endpoint_is_static_and_database_independent():
    response = TestClient(app).get("/radius/capabilities")

    assert response.status_code == 200
    assert response.json() == get_protocol_capabilities()
    assert response.headers["cache-control"] == "public, max-age=300"
