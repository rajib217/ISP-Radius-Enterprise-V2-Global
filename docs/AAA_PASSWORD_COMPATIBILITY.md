# Subscriber authentication protocol compatibility and security design

## Status

- Current production path: PAP over the protected FreeRADIUS 3.2 REST integration.
- Current credential at rest: Argon2id password hash only.
- CHAP: not supported.
- MS-CHAPv1/v2: not supported.
- EAP: not supported. EAP-MSCHAPv2 is also not supported.
- The deployment policy fragment explicitly rejects CHAP, MS-CHAP and EAP request attributes before evaluating PAP, when that fragment is merged into the active virtual server.
- This document records the security constraints and implementation gates. It does not claim that any additional protocol has been implemented.

## Why the current Argon2id hash is insufficient

Challenge-response protocols do not submit the original password to the application for ordinary Argon2id verification. The server must possess protocol-compatible credential material or delegate verification to a trusted authentication authority.

FreeRADIUS documents only three viable MS-CHAP credential paths: cleartext password, the corresponding NT/LM hash, or delegation to a Samba/Windows domain controller through `ntlm_auth`. A salted Argon2id hash is not interchangeable with an NT hash and cannot be converted into one.

The FreeRADIUS 3.2 `rlm_mschap` module requires either `Password.Cleartext` or `Password.NT` for local verification. EAP-MSCHAPv2 uses the same MS-CHAP credential requirements; enabling EAP does not remove them.

References:
- FreeRADIUS MS-CHAP module guidance: https://github.com/FreeRADIUS/freeradius-server/blob/master/doc/antora/modules/howto/pages/modules/mschap/index.adoc
- FreeRADIUS 3.2 request processing and Auth-Type selection: https://www.freeradius.org/documentation/freeradius-server/3.2.12/concepts/session/processing.html
- RFC 1994, PPP Challenge Handshake Authentication Protocol (CHAP): https://www.rfc-editor.org/rfc/rfc1994
- RFC 2759, Microsoft PPP CHAP Extensions, Version 2: https://www.rfc-editor.org/rfc/rfc2759
- RFC 3748, Extensible Authentication Protocol (EAP): https://www.rfc-editor.org/rfc/rfc3748

## Protocol assessment

| Method | Required server-side material | Current status | Security decision |
|---|---|---|---|
| PAP | Submitted password, verified against Argon2id | Implemented | Keep as the default where the NAS and protected transport support it |
| CHAP | Cleartext-equivalent password material to calculate/verify the challenge response | Unsupported | Do not add a plaintext or generally retrievable password column |
| MS-CHAPv2 | Cleartext-equivalent material, an NT hash, or a trusted external verifier | Unsupported | Prefer delegated verification; if local NT-hash support is ever selected, require a separate threat model and protected credential lifecycle |
| EAP | A selected EAP method, supplicant compatibility, certificates/keys as applicable, and method-specific backend | Unsupported | Separate architecture and rollout; do not claim generic EAP support |
| EAP-MSCHAPv2 | EAP-TTLS/PEAP or other appropriate EAP method plus valid MS-CHAPv2 credential backend | Unsupported | Must not be marked supported until both EAP and MS-CHAPv2 are independently validated |

## Security constraints

1. Never store subscriber plaintext passwords.
2. Never derive an NT hash from the existing Argon2id hash. That operation is cryptographically impossible.
3. Never treat an NT hash as a harmless one-way password hash. It is password-equivalent material and enables offline password guessing and pass-the-hash-style abuse.
4. Never return cleartext passwords or NT hashes from a general-purpose REST endpoint to FreeRADIUS or a browser.
5. Keep tenant resolution bound to the authenticated NAS source. Unknown or ambiguous NAS mappings must fail closed.
6. Do not weaken PAP's Argon2id verification path while introducing another method.
7. Do not accept client-supplied tenant identifiers to select subscriber credentials.
8. All new credential operations require audit events, strict rate limits, bounded request sizes, secret redaction, and negative cross-tenant tests.

## Recommended implementation sequence

### Stage A: protocol boundary and deployment validation

- Keep PAP as the only enabled method.
- [x] Add a pluggable application-level authentication dispatcher. The production registry contains only the existing PAP/Argon2id verifier; CHAP, MS-CHAP and EAP are rejected before database access unless a separately reviewed verifier is explicitly registered in a non-production/custom dispatcher.
- [x] Add a FreeRADIUS 3.2.x configuration-validation command that checks the installed server version and invokes the server's own active-configuration syntax check.
- [ ] Verify the merged policy and REST module on each supported target distribution, and perform live NAS interoperability tests.
- [x] Build a versioned backend protocol capability contract at `GET /radius/capabilities`; PAP is the only production-enabled method.
- [x] Add representative request-attribute fixtures for PAP, CHAP, MS-CHAPv2 and EAP. These are structural fixtures, not valid packet captures or cryptographic test vectors.

See [RADIUS Protocol Capability Contract](RADIUS_PROTOCOL_CAPABILITIES.md) for the response schema, compatibility rules and fixture scope.

### Stage B: choose and validate an MS-CHAPv2 verifier

- [x] Document threat actors, assets, trust boundaries, verifier options, security controls and release gates in [MS-CHAPv2 Secure Verifier Architecture](MSCHAPV2_VERIFIER_THREAT_MODEL.md).
- [x] Document the isolated external-verifier POC plan, tenant-safe identity contract, package inventory and acceptance criteria in [MS-CHAPv2 External Verifier POC Plan](MSCHAPV2_EXTERNAL_VERIFIER_POC.md).
- [x] Define the initial supported OS as Ubuntu Server 24.04 LTS (Noble), amd64. CI run [46835852406](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/46835852406) recorded FreeRADIUS packages `3.2.5+dfsg-3~ubuntu24.04.3` (`freeradius`, `freeradius-common`, `freeradius-config`, `freeradius-rest`, `freeradius-utils`) and Samba packages `2:4.19.5+dfsg-4ubuntu9.8` (`samba-common-bin`, `winbind`). These are observed CI package versions, not immutable production pins; clean target-host and release validation remain required.
- [ ] Prove the server-owned mapped-principal handoff with synthetic tenants before writing runtime integration code.
- [ ] Prove helper transport does not expose MS-CHAP challenge/response in process arguments; assess the Samba `ntlm-server-1` stdio protocol against the exact packaged FreeRADIUS module.
- [ ] Run the non-production external-verifier POC only after the preceding gates pass.

The external Samba/winbind verifier is the preferred candidate because it avoids adding NT hashes to the application database, but it introduces a separate identity authority and operational dependency. Application-managed KMS-encrypted NT hashes are not selected and require a separate explicit risk approval before any implementation.

Do not choose KMS encryption merely because the project already has an AWS KMS adapter for operator TOTP. Subscriber credentials have a different threat model, key policy, access boundary, recovery procedure and operational impact. See [MS-CHAPv2 Secure Verifier Architecture](MSCHAPV2_VERIFIER_THREAT_MODEL.md) for the full analysis.

### Stage C: implementation gates

Before enabling MS-CHAPv2:

- Select and document the verifier architecture.
- Define how new and rotated subscriber passwords provision both Argon2id and any method-specific verifier material.
- Define how existing subscribers migrate. Existing Argon2id hashes cannot be backfilled into NT hashes; subscribers must re-enter/reset their password or authenticate against an external authority.
- Validate FreeRADIUS 3.2 behavior on supported distributions, including MPPE key handling if required by the NAS.
- Add RFC known-answer tests, malformed-input tests, replay/duplicate handling, tenant-isolation tests, and verifier-unavailable fail-closed tests.
- Add operational procedures for key rotation, external verifier outage, credential reset, backup/restore, and incident response.

### Stage D: CHAP and EAP separately

CHAP needs its own secure verification path because ordinary Argon2id verification cannot validate a CHAP response. Do not expose cleartext credentials to FreeRADIUS merely to make its built-in CHAP module work.

EAP is a separate project: select the exact method (for example, EAP-TTLS or PEAP), certificate issuance and renewal model, supplicant support matrix, server identity validation, key derivation, and NAS interoperability tests. EAP-MSCHAPv2 inherits the MS-CHAPv2 credential requirements.

## Current implementation boundary

The application routes subscriber verification through a pluggable authentication dispatcher. Its production registry contains only PAP, backed by the existing Argon2id verifier. The supplied FreeRADIUS virtual-server policy fragment rejects CHAP, MS-CHAP and EAP attributes before the PAP branch, and rejects all requests without `User-Password`. The fragment must be merged into the active virtual server; it is not a complete standalone server configuration. The deployment validator checks that the selected binary is FreeRADIUS 3.2.x and invokes `freeradius -XC` against the selected active configuration directory. Neither the validator nor a successful syntax check proves NAS interoperability.

CHAP, MS-CHAPv1/v2 and EAP remain unsupported; the dispatcher rejects an unregistered method before touching the database. A custom verifier can be registered in isolation for development and testing, but that does not enable a method in the production FreeRADIUS configuration or establish protocol support.

No migration or credential-schema change is authorized by this design.
