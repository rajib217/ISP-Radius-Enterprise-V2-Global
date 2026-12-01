"""Versioned, backend-owned subscriber authentication capability contract."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

PROTOCOL_CAPABILITY_VERSION = "1.0.0"

_PROTOCOL_CAPABILITIES: dict[str, Any] = {
    "contract_version": PROTOCOL_CAPABILITY_VERSION,
    "radius_server": {
        "product": "FreeRADIUS",
        "supported_version": "3.2.x",
    },
    "methods": [
        {
            "id": "pap",
            "display_name": "PAP",
            "status": "supported",
            "production_enabled": True,
            "required_request_attributes": ["User-Name", "User-Password"],
            "optional_request_attributes": ["NAS-IP-Address"],
            "notes": (
                "Password is verified by the application using the subscriber "
                "Argon2id hash over the protected REST integration."
            ),
        },
        {
            "id": "chap",
            "display_name": "CHAP",
            "status": "unsupported",
            "production_enabled": False,
            "required_request_attributes": ["User-Name", "CHAP-Password"],
            "optional_request_attributes": ["CHAP-Challenge"],
            "notes": (
                "No CHAP verifier is registered. The Argon2id password hash "
                "cannot verify a CHAP challenge response."
            ),
        },
        {
            "id": "mschapv2",
            "display_name": "MS-CHAPv2",
            "status": "unsupported",
            "production_enabled": False,
            "required_request_attributes": [
                "User-Name",
                "MS-CHAP-Challenge",
                "MS-CHAP2-Response",
            ],
            "optional_request_attributes": ["MS-CHAP-Error"],
            "notes": (
                "No MS-CHAPv2 verifier is registered. A separately reviewed "
                "trusted verifier architecture is required."
            ),
        },
        {
            "id": "eap",
            "display_name": "EAP",
            "status": "unsupported",
            "production_enabled": False,
            "required_request_attributes": ["EAP-Message", "Message-Authenticator"],
            "optional_request_attributes": ["User-Name"],
            "notes": (
                "No EAP method is selected or enabled. EAP support requires "
                "a method-specific supplicant, certificate and verifier design."
            ),
        },
    ],
}


def get_protocol_capabilities() -> dict[str, Any]:
    """Return an independent JSON-serializable snapshot of the current contract."""
    return deepcopy(_PROTOCOL_CAPABILITIES)
