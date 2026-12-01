# Versioned RADIUS Protocol Capability Contract

## Contract

- Endpoint: `GET /radius/capabilities`
- Contract version: `1.0.0`
- Current target: FreeRADIUS 3.2.x
- Authentication: none; this response contains deployment capability metadata only and no tenant, subscriber, credential or secret data.
- Cache policy: public, max-age=300 seconds.

The endpoint is static and does not acquire a PostgreSQL connection. The response is backend-owned and includes each method's stable identifier, display name, support status, production-enabled flag, required/optional representative request attributes and implementation notes.

## Current production capability

| Method | Status | Production enabled | Representative request attributes |
|---|---|---:|---|
| PAP | Supported | Yes | User-Name, User-Password |
| CHAP | Unsupported | No | User-Name, CHAP-Password; optional CHAP-Challenge |
| MS-CHAPv2 | Unsupported | No | User-Name, MS-CHAP-Challenge, MS-CHAP2-Response |
| EAP | Unsupported | No | EAP-Message, Message-Authenticator; optional User-Name |

The attribute lists describe representative request shapes for capability and fixture validation. They are not a complete substitute for the relevant RFC, FreeRADIUS dictionary, or packet-level validation. EAP is a framework, not one single authentication method. No EAP method is selected or enabled by this contract.

## Fixtures

Representative redacted request shapes live in `tests/fixtures/radius_protocol_requests/v1.json`. They are structural fixtures, not captured RADIUS packets and not cryptographic known-answer vectors. Binary values are redacted placeholders. Tests verify that each fixture's required attributes agree with the versioned contract and that only PAP is marked production-enabled.

## Compatibility and change control

- Additive optional metadata may be introduced within a compatible contract revision.
- Changes to method identifiers, support semantics, required attributes, or response structure require a new major contract version and an explicit migration note.
- Never infer support from a request attribute being present. Production support is the backend's explicit `production_enabled` value.
- A custom authentication dispatcher or a test-only verifier does not change production capabilities.
- Do not advertise CHAP, MS-CHAPv2 or EAP until credential/verifier architecture, FreeRADIUS policy, RFC tests and target NAS interoperability are complete.
- The endpoint does not enable methods or configure FreeRADIUS. Deployment configuration remains separately validated.

## References

- RFC 2865, RADIUS: https://www.rfc-editor.org/rfc/rfc2865
- RFC 1994, PPP CHAP: https://www.rfc-editor.org/rfc/rfc1994
- RFC 2759, MS-CHAPv2: https://www.rfc-editor.org/rfc/rfc2759
- RFC 3748, EAP: https://www.rfc-editor.org/rfc/rfc3748
- RFC 3579, RADIUS Support for EAP: https://www.rfc-editor.org/rfc/rfc3579
- FreeRADIUS 3.2.12 reference standard: [FREERADIUS_3_2_REFERENCE_STANDARD.md](FREERADIUS_3_2_REFERENCE_STANDARD.md)
