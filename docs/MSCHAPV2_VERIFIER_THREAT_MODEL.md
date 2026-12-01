# MS-CHAPv2 Secure Verifier Architecture: Threat Model and Decision Gate

## Status

**Design only. No MS-CHAPv2 production support is implemented or enabled.**

PAP remains the only production-enabled method. Subscriber credentials remain Argon2id hashes. This document evaluates verifier architectures before any schema, API, FreeRADIUS policy, or credential lifecycle change.

## 1. Problem

MS-CHAPv2 is a challenge-response protocol. Its verifier cannot validate a response using only the application's existing salted Argon2id hash. FreeRADIUS 3.2 documents three viable paths: cleartext-equivalent password material, the corresponding NT hash, or delegation to a trusted Samba/Windows authority (commonly via `ntlm_auth`). EAP-MSCHAPv2 inherits the same MS-CHAPv2 verifier requirement.

The existing Argon2id PAP path must not be weakened or replaced to enable another protocol.

## 2. Assets and security objectives

Assets include subscriber authentication secrets and verifier material; tenant/subscriber identity; NAS shared secrets and NAS-to-tenant mappings; external verifier credentials and trust relationships; authentication availability, latency and audit evidence; and FreeRADIUS/application transport secrets.

Objectives:
- Never expose plaintext subscriber passwords to the application database, logs, operators, frontend or general-purpose APIs.
- Treat NT hashes as password-equivalent secrets, not harmless password hashes.
- Prevent one tenant, NAS or subscriber from selecting or querying another tenant's verifier.
- Fail closed on verifier timeout, malformed response, unavailable trust domain, unknown account or ambiguous identity.
- Preserve Argon2id PAP verification and existing password reset/change behavior.
- Make the verifier independently disableable and observable without leaking credentials.

## 3. Threat actors and trust boundaries

| Actor/component | Trust boundary | Threats |
|---|---|---|
| Subscriber device | Untrusted | Online guessing, malformed responses, username/domain manipulation |
| Compromised NAS | Untrusted beyond configured RADIUS client identity | Spoofed attributes, replay, cross-tenant attempts |
| Tenant operator | Privileged, not a credential custodian | Unauthorized verifier selection or credential export |
| ISP RADIUS application | Trusted application boundary, still compromisable | Database exfiltration, confused-deputy requests |
| FreeRADIUS host | High-trust authentication boundary | Process compromise, debug-log leakage, unsafe helper execution |
| External verifier/domain controller | Separate high-trust authority | Account compromise, trust misconfiguration, outage |
| Database/backup operators | Infrastructure privileged | Offline extraction of password-equivalent material |
| CI/deployment pipeline | Supply-chain boundary | Secret leakage through logs, images, artifacts or environment |

## 4. Architecture options

### Option A: External verifier authority (preferred candidate)

Delegate verification from FreeRADIUS to a dedicated authority, for example Samba/winbind `ntlm_auth` backed by a suitably managed domain authority.

**Advantages**
- Existing Argon2id credential store remains unchanged.
- No NT hashes need to be introduced into the product database.
- Credential lifecycle remains in a dedicated identity system.
- FreeRADIUS 3.2 documents this integration path.

**Costs and risks**
- Requires a domain/workgroup trust and account lifecycle suitable for ISP subscribers.
- Requires per-subscriber or per-tenant external identity mapping and reconciliation.
- Adds verifier availability and latency as authentication dependencies.
- Username normalization, realm stripping, domain selection and tenant isolation must be deterministic.
- Helper invocation must use a fixed executable path and safe argument construction, never interpolated shell input.
- Samba/winbind configuration, machine secrets and service permissions become sensitive deployment assets.

**Assessment:** Preferred for a non-production proof-of-concept because it avoids storing NT hashes in the application database. Not approved for production until identity ownership, tenant mapping, operations, throughput and failure behavior are proven.

### Option B: Application-managed NT hash encrypted with KMS

Store NT hash material separately using envelope encryption and KMS/HSM-backed key wrapping. A narrowly scoped verifier adapter would decrypt only for the verification operation.

**Advantages**
- Supports standalone ISP deployments without an external domain authority.
- Keeps subscriber identity and lifecycle in the product's tenant model.
- Avoids plaintext password storage.

**Costs and risks**
- NT hashes enable offline password guessing; encryption at rest does not remove that risk.
- Compromise of the application runtime plus decryption authority may expose all subscriber NT hashes.
- Requires KMS availability, rotation, backup/restore and disaster-recovery procedures.
- Password changes must update Argon2id and NT verifier material atomically.
- Existing Argon2id hashes cannot be converted. Users must re-enter/reset passwords to provision additional verifier material.
- Database exports, replicas, backups, logs and support tooling must never reveal decrypted material.

**Assessment:** Not selected. Reconsider only after formal product risk acceptance, a separate KMS threat model, credential lifecycle design and explicit approval.

### Option C: Plaintext or reversible subscriber passwords

**Rejected.** This materially increases the impact of database, backup, application and operator compromise.

### Option D: Derive NT hash from Argon2id

**Impossible.** Argon2id is a salted one-way password hash. It cannot be reversed or transformed into the NT hash. Do not implement a conversion job or imply otherwise.

## 5. Recommended direction

Build a non-production proof-of-concept for **Option A, external verifier authority**, without changing production credentials or enabling MS-CHAPv2.

The proof-of-concept must answer:
1. Can identity mapping bind tenant + subscriber to a stable external principal without trusting NAS-supplied tenant/domain values?
2. Can FreeRADIUS 3.2.12 invoke the verifier with a fixed, safely parameterized command and validated username/domain?
3. Can the installer provision and validate required Samba/winbind packages and trust configuration without printing secrets?
4. What are measured p50/p95/p99 verifier latency and sustainable authentication rate?
5. How do timeout, verifier outage, disabled/locked/expired account, unknown account and malformed helper output map to fail-closed RADIUS responses?
6. How are account creation, password reset, disablement, deletion, tenant offboarding and periodic reconciliation handled?
7. Can the verifier be isolated per tenant or safely shared with explicit tenant-to-domain policy?

No production capability changes as part of this design.

## 6. Mandatory controls for any future implementation

### Identity and tenant binding
- Derive tenant identity only from trusted NAS mapping and server-side subscriber lookup.
- Resolve the external principal from a server-owned mapping, never directly from untrusted User-Name, realm or vendor attributes.
- Enforce mapping uniqueness and tenant ownership.
- Reject missing, duplicate, stale or cross-tenant mappings.

### Process and network security
- Use a fixed absolute helper path and fixed argument template.
- Do not invoke a shell with interpolated request attributes.
- Enforce strict execution timeout, concurrency limits, bounded output and process resource limits.
- Run under a dedicated unprivileged service account.
- Restrict Unix socket, winbind and domain-controller network access.
- Never log challenge/response material, NT hashes, machine secrets or passwords.

### Availability and failure semantics
- Verifier success is the only path to Access-Accept.
- Timeout, helper error, malformed output, dependency outage and ambiguous identity fail closed.
- Never silently fall back to PAP, CHAP, local guessing or a weaker verifier after external verifier failure.
- Use bounded retries only where protocol and latency budgets permit; avoid retry storms.
- Expose aggregate health, latency and error metrics without subscriber secrets.

### Operations and audit
- Audit configuration and tenant-mapping changes and verifier enable/disable actions.
- Exclude credentials and challenge-response payloads from audit events.
- Define rotation and recovery for machine account secrets and service credentials.
- Document backup, restore, trust rejoin, domain outage and emergency disablement.
- Keep the feature disabled by default and production capability disabled until every release gate passes.

## 7. Test and release gates

### Design and unit tests
- Deterministic identity mapping and tenant isolation.
- Username, realm and domain normalization edge cases.
- Fail-closed behavior for every helper exit status and malformed output.
- Timeout, process termination and concurrency bounds.
- Secret redaction in application, FreeRADIUS, helper and CI logs.
- No fallback to PAP or another method on verifier failure.

### Integration tests
- Exact FreeRADIUS 3.2.12 package/configuration.
- Samba/winbind version and helper protocol pinned per deployment profile.
- Valid and invalid MS-CHAPv2 test vectors from RFC 2759.
- Disabled, locked, expired and unknown external accounts.
- Verifier outage and recovery.
- Cross-tenant mapping attempts.
- EAP-MSCHAPv2 remains separately disabled until EAP method, certificate/tunnel policy and supplicant interoperability are independently designed and tested.

### Operational gates
- Target-distribution installation and upgrade tests.
- Installer secret handling and idempotent recovery.
- Load test and latency budget.
- Key/trust rotation and disaster recovery.
- Security review and explicit product approval.

## 8. Explicit non-goals

This design does not enable CHAP, MS-CHAPv2, EAP or EAP-MSCHAPv2; add NT hash/plaintext columns; change subscriber password creation/reset/authentication APIs; change the PAP Argon2id verifier; introduce a database migration; or treat an external verifier as a tenant/NAS identity authority.

## 9. References

- FreeRADIUS 3.2.12 request processing and Auth-Type selection: https://www.freeradius.org/documentation/freeradius-server/3.2.12/concepts/session/processing.html
- FreeRADIUS MS-CHAP module guidance: https://github.com/FreeRADIUS/freeradius-server/blob/master/doc/antora/modules/howto/pages/modules/mschap/index.adoc
- RFC 2759, Microsoft PPP CHAP Extensions, Version 2: https://www.rfc-editor.org/rfc/rfc2759
- RFC 3079, Deriving Keys for use with Microsoft Point-to-Point Encryption: https://www.rfc-editor.org/rfc/rfc3079
- Samba `ntlm_auth` and winbind behavior must be validated against the exact Samba release selected for deployment.

## 10. Decision record

- **Current decision:** PAP/Argon2id remains the only production method.
- **Preferred candidate for investigation:** External verifier authority (Option A).
- **Rejected:** Plaintext/reversible password storage and deriving NT hash from Argon2id.
- **Not approved:** Application-managed encrypted NT hash (Option B).
- **Next action:** Non-production proof-of-concept and deployment compatibility matrix after external identity mapping and supported Samba/FreeRADIUS package versions are specified.
- **Approval required:** Any production credential schema, password lifecycle, FreeRADIUS policy or protocol capability change.
