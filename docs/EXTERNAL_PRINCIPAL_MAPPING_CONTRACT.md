# Tenant-Safe External Principal Mapping Contract

## Status and scope

**Design contract only. No production verifier, schema migration, API, directory join or credential change is authorized by this document.**

This contract defines how a future non-production MS-CHAPv2 verifier experiment may bind a RADIUS request to an external directory principal without allowing packet attributes to select a tenant, domain or verifier. PAP/Argon2id remains the only production-enabled authentication method.

The first POC must use synthetic tenants, synthetic subscribers and a dedicated lab authority. It must not connect to production infrastructure.

## 1. Security objective

A successful external verification must be attributable to this server-resolved tuple:

`(trusted NAS, tenant, subscriber, authority, immutable principal)`

Every element is resolved from server-owned configuration and records. No request-supplied value may override any element of this tuple.

The POC must demonstrate that two tenants can use the same visible subscriber login without sharing identity or authority selection.

## 2. Authoritative resolution sequence

The sequence is mandatory:

1. **Identify the NAS client.** Resolve the packet's actual network source address against the configured RADIUS client inventory. Do not use `NAS-Identifier`, `Called-Station-Id`, a packet tenant ID, or forwarded/proxy metadata as the tenant authority.
2. **Resolve tenant.** Obtain tenant ID only from the matched, enabled server-owned NAS client record. Missing, duplicate, disabled or ambiguous NAS records reject the request.
3. **Resolve subscriber.** Perform the existing subscriber lookup within that tenant. The request's `User-Name` may be used only as the login lookup key under the existing documented normalization rules. It is never an authority/domain selector. If existing lookup semantics cannot safely distinguish the subscriber, reject rather than inventing new parsing rules in the verifier.
4. **Resolve mapping.** Load exactly one active external-principal mapping by the resolved tenant and subscriber IDs. Do not search globally by username, domain string or SID.
5. **Resolve authority.** Load the authority referenced by that mapping and verify that it is enabled and owned/authorized for the same tenant. The POC baseline is tenant-exclusive authority ownership: an authority record belongs to one tenant only. Cross-tenant shared authorities are out of scope until a separate explicit trust and isolation design exists.
6. **Resolve immutable principal.** Use the mapping's immutable directory object identifier (preferably object SID for the Samba/AD POC) as the identity anchor. The canonical directory username and domain are metadata used to invoke and audit the selected authority, not selectors derived from the RADIUS packet.
7. **Invoke verifier.** Pass only the server-resolved canonical principal to a fixed, reviewed verifier invocation. The verifier must not receive a packet-controlled command, executable path, domain, realm or arbitrary argument fragment.
8. **Map result.** Access-Accept is possible only for an unambiguous active mapping and an authoritative verifier success. Every other result is reject/fail-closed. No fallback to PAP, local hashes or another verifier is allowed on verifier failure.

The POC must instrument the resolution result using synthetic opaque IDs, not usernames, SIDs, challenge-response data or secrets.

## 3. Logical data contract

This is a logical model for fixtures and design review, not a migration specification.

### External authority

- `authority_id`: opaque server-generated identifier.
- `tenant_id`: owning tenant; one authority belongs to exactly one tenant in the initial design.
- `authority_type`: `samba_ad` for the first isolated non-production POC. Windows AD is deferred to a separate compatibility phase.
- `canonical_domain`: configured canonical directory domain/realm.
- `forest_or_directory_id`: stable configured directory identity, not a packet field.
- `enabled`: explicit administrative state.
- `created_at`, `updated_at`: lifecycle timestamps.

Authority endpoint, bind credentials, machine secrets and trust material are separate deployment secrets. They must never be included in ordinary API responses, mapping rows, audit payloads or logs.

### Subscriber external-principal mapping

- `mapping_id`: opaque server-generated identifier.
- `tenant_id`: tenant owner.
- `subscriber_id`: existing application subscriber identifier.
- `authority_id`: reference to an authority owned by the same tenant.
- `external_object_id`: immutable directory principal identifier, preferably object SID.
- `canonical_username`: provisioned directory username, not copied from each request.
- `canonical_domain`: provisioned canonical domain/realm, consistent with the referenced authority.
- `state`: pending, active, disabled or revoked.
- `created_at`, `updated_at`, `revoked_at`: lifecycle timestamps.

A display name, email address, mutable login name or RADIUS `User-Name` is not an immutable principal identifier.

## 4. Integrity and uniqueness requirements

Any future schema must enforce these properties in the database, not only in application code:

- A mapping's `(tenant_id, subscriber_id)` identifies at most one current mapping.
- The referenced authority must have the same `tenant_id` as the mapping. Use a composite foreign key or equivalent database-enforced constraint.
- `(authority_id, external_object_id)` is unique. One directory principal cannot be attached to two subscribers under the same authority.
- An authority identifier is never accepted from the RADIUS packet or tenant operator's untrusted request body as an authorization decision.
- Active mapping and authority state are checked at authentication time; cached mappings must have bounded lifetime and explicit invalidation.
- A mapping cannot be transferred between tenants by updating only `tenant_id`. Transfer requires revoke old mapping, audited authorization, and creation of a new mapping under the destination tenant.
- Disabling/offboarding a subscriber, authority or tenant makes the mapping unusable immediately according to the authoritative lifecycle state.

The exact PostgreSQL DDL, indexes, deferrability and migration strategy are intentionally deferred until the logical contract is reviewed and the external authority type is selected.

## 5. Request attributes: allowed and forbidden influence

| Input | Permitted use | Forbidden use |
|---|---|---|
| Actual packet source address | Match configured NAS client | Trust proxy-provided or packet-claimed source identity |
| `User-Name` | Existing tenant-scoped subscriber login lookup | Select tenant, authority, domain or external principal directly |
| `NAS-Identifier` | Optional NAS metadata after client authentication | Override NAS record or tenant |
| `Called-Station-Id` | Optional policy/diagnostic metadata | Select tenant or external authority |
| Realm/domain in `User-Name` | Optional consistency check against server-owned mapping, if explicitly specified | Select or switch directory authority |
| Packet tenant/customer ID | No authority | Any tenant selection or database scope |
| `User-Password` | Existing PAP flow only | Pass to MS-CHAPv2 helper or log |
| MS-CHAP challenge/response | Protocol input to the selected verifier only | Log, persist, expose in metrics or use to select identity |

A mismatch between an optional packet realm and the server-owned mapping must follow a documented strict policy. The initial POC should reject mismatches, but must not use the supplied realm to select another authority.

## 6. Fail-closed conditions

Reject without invoking an external authority when any of the following applies:

- NAS client is unknown, disabled or ambiguous.
- Tenant cannot be resolved from the NAS record.
- Subscriber is absent, disabled or not uniquely resolved within the tenant.
- Mapping is missing, duplicated, inactive, stale or belongs to another tenant.
- Authority is missing, disabled, not tenant-owned or inconsistent with the mapping.
- Immutable principal identifier is absent or duplicated.
- Packet identity data conflicts with the server-owned mapping under the POC's strict consistency policy.

After invocation, reject on timeout, process failure, unexpected exit status, malformed output, trust failure, domain outage, unknown/disabled/locked/expired principal or concurrency exhaustion. Never fall back to PAP, a local NT hash or a different authority.

## 7. Synthetic two-tenant acceptance fixture

The minimum fixture contains:

| Record | Tenant A | Tenant B |
|---|---|---|
| NAS client | `nas-a`, source `192.0.2.10` | `nas-b`, source `198.51.100.20` |
| Subscriber login | `alice` | `alice` |
| Authority | `authority-a`, `A.LAB` | `authority-b`, `B.LAB` |
| Immutable principal | `S-1-5-21-100-200-300-1101` | `S-1-5-21-400-500-600-1101` |

These are documentation-only reserved example addresses and synthetic identifiers. They are not real deployment values.

Required tests:

1. NAS A plus login `alice` resolves only tenant A, authority A and principal A.
2. NAS B plus login `alice` resolves only tenant B, authority B and principal B.
3. NAS A with a forged `B.LAB\\alice` or `alice@B.LAB` cannot select authority B; strict realm mismatch rejects.
4. NAS B with a forged tenant-A identifier cannot resolve tenant A.
5. Forged `NAS-Identifier` and `Called-Station-Id` cannot change the matched NAS or tenant.
6. Mapping A referencing authority B fails the composite tenant ownership check.
7. Duplicate mapping for one tenant/subscriber and duplicate principal assignment within an authority are rejected by integrity constraints.
8. Disabled, revoked, stale and missing mappings never invoke the helper.
9. Helper timeout, unavailable authority and malformed result never produce Access-Accept and never trigger PAP fallback.
10. Same visible username across tenants does not create a cross-tenant lookup or reveal whether the other tenant's principal exists.

Tests must assert the exact resolved opaque IDs and helper invocation count. Logs and failure messages must not include the synthetic challenge/response payload, password, SID, machine secret or helper credentials.

## 8. Operational and audit contract

- Mapping creation, replacement, disablement, revocation and authority changes require privileged server-side authorization, recent MFA where policy requires it, and an audit event.
- Audit events include opaque tenant, subscriber, mapping and authority IDs plus actor/action/outcome. They exclude passwords, NT hashes, machine secrets, challenge/response values and raw helper output.
- Mapping changes invalidate relevant caches before the next authentication can use the old mapping.
- Metrics use bounded labels such as outcome category and authority ID only if cardinality is controlled. Never label by subscriber, username, SID or challenge data.
- The verifier runs under a dedicated least-privilege service identity with fixed executable path, bounded timeout, concurrency and output.
- No production directory join, credential provisioning or production protocol capability is part of the POC.

## 9. Decisions still required before runtime implementation

1. Samba AD is selected for the first isolated, synthetic, non-production lab. Use two independent authorities with no trust relationship; Windows AD is deferred.
2. Confirm the exact FreeRADIUS 3.2.5 Ubuntu package behavior and Samba 4.19.5 helper options from clean target-host evidence. CI package availability alone is insufficient.
3. Prove that the selected native `rlm_mschap` integration can receive the mapped canonical principal without request-derived domain/realm expansion. If it cannot, stop and design a narrowly scoped adapter; do not interpolate request data into a shell command.
4. Decide whether the external directory is authoritative for password lifecycle in any future production design. No password synchronization is implemented by this contract.
5. Complete the clean Ubuntu Server 24.04 LTS amd64 host validation and live PAP/NAS test before the external-verifier POC.
6. Follow the isolated setup, evidence, acceptance and cleanup plan in [Samba AD Isolated Verifier Lab](SAMBA_AD_ISOLATED_VERIFIER_LAB.md).

## 10. Explicit non-goals

This document does not enable CHAP, MS-CHAPv2, EAP or EAP-MSCHAPv2; change production FreeRADIUS policy; add a migration, API or credential field; join a domain; provision accounts; or approve an external verifier for production.

## References

- [MS-CHAPv2 External Verifier POC Plan](MSCHAPV2_EXTERNAL_VERIFIER_POC.md)
- [MS-CHAPv2 Secure Verifier Architecture](MSCHAPV2_VERIFIER_THREAT_MODEL.md)
- [AAA Password Compatibility](AAA_PASSWORD_COMPATIBILITY.md)
- [FreeRADIUS 3.2.12 Concepts](https://www.freeradius.org/documentation/freeradius-server/3.2.12/concepts/index.html)
- [RFC 2759](https://www.rfc-editor.org/rfc/rfc2759)
- [Samba ntlm_auth manual](https://www.samba.org/samba/docs/current/man-html/ntlm_auth.1.html)
