# FreeRADIUS 3.2.12 Reference and Engineering Standard

## Project requirement

Use the official FreeRADIUS Server 3.2.12 documentation as the primary implementation and operational reference for all FreeRADIUS integration work in ISP RADIUS Enterprise V2:

https://www.freeradius.org/documentation/freeradius-server/3.2.12/concepts/index.html

This is a persistent project requirement. When a concept is unclear, do not guess or invent FreeRADIUS behavior. Research the relevant 3.2.12 documentation section, verify protocol behavior against the applicable RFC and module documentation, then record the resolved decision here or in the relevant architecture/design document before implementation.

## Required concept coverage

Implementation and review must account for the documented FreeRADIUS concepts, including:

- RADIUS and FreeRADIUS overview and server responsibilities.
- AAA separation: authentication, authorization and accounting are distinct operations and policies.
- RADIUS system components, especially Network Access Server (NAS), RADIUS server and datastores.
- RADIUS sessions, session messages, packet attributes and message processing.
- Protocol behavior and the distinction between RADIUS transport, authentication methods and EAP methods.
- Authentication integrations such as LDAP where selected.
- Password storage formats and their compatibility constraints with each authentication method.
- Module responsibilities, virtual servers, request processing sections, policy ordering, configuration validation and debugging, as applicable to the selected deployment.

The Concepts index identifies these sections and links to the detailed guides. Use the version-pinned 3.2.12 documentation rather than silently relying on 4.0 development documentation or another version.

## Engineering rules

1. **Version discipline:** target FreeRADIUS 3.2.x for the current integration. Pin and test the exact package version used by each supported deployment profile. Do not assume configuration compatibility with 4.0 or older 3.x releases.
2. **Correct AAA semantics:** keep authentication, authorization and accounting behavior separate. An Access-Accept is not an accounting record; accounting events and session state must follow the correct RADIUS lifecycle.
3. **NAS trust boundary:** authenticate and identify NAS clients using configured shared secrets and trusted source/network identity. Never trust a client-supplied tenant ID or arbitrary NAS identity to select a tenant.
4. **Attribute correctness:** use documented RADIUS attributes, types, operators and packet semantics. Validate required, optional, repeated and vendor-specific attributes; do not invent attribute names or infer semantics from a vendor label.
5. **Processing order:** understand FreeRADIUS request-processing sections and module return codes before changing policy. Ensure reject/fail behavior is explicit and unsupported methods cannot silently fall through to a weaker method.
6. **Credential compatibility:** match stored credential material to the selected authentication method. Argon2id verification supports the existing PAP flow but cannot be transformed into CHAP/MS-CHAP verifier material. Never add plaintext or password-equivalent storage without a documented threat model and approved design.
7. **Accounting and sessions:** preserve idempotent event ingestion, correct Start/Interim-Update/Stop lifecycle handling, duplicate/out-of-order event behavior, and transactionally consistent session projections.
8. **Failure behavior:** explicitly define behavior for unavailable databases, datastores, REST endpoints and external verifiers. Protected authentication must fail closed where verification cannot be completed.
9. **Deployment validation:** validate configuration using the target FreeRADIUS binary and package, run debug mode in a controlled environment, test with representative NAS packets, and maintain an interoperability matrix. Documentation review alone is not deployment validation.
10. **Evidence and traceability:** record the documentation section, applicable RFC, chosen behavior, tests and any version-specific caveat in the relevant design document or pull request.

## Supported deployment baseline

The initial supported server profile is Ubuntu Server 24.04 LTS (Noble), amd64. Other OS releases and architectures are not officially supported until independently validated. The Ubuntu 24.04 repository FreeRADIUS package is the deployment candidate; capture its exact installed version and run the configuration and integration gates against that binary. The project's 3.2.12 documentation remains the engineering reference, not proof that the distribution package is 3.2.12. Record and resolve any version-specific behavior differences explicitly. See [MS-CHAPv2 External Verifier POC](MSCHAPV2_EXTERNAL_VERIFIER_POC.md) for package evidence commands and gates.

## Current project boundary

- Current implemented subscriber authentication: PAP through the protected FreeRADIUS REST integration, with Argon2id verification in the application.
- CHAP, MS-CHAPv2 and EAP are not currently supported.
- Do not enable or advertise unsupported methods until their credential/verifier architecture, FreeRADIUS policy, protocol tests and deployment validation are complete.
- See [AAA Password Compatibility](AAA_PASSWORD_COMPATIBILITY.md) for the current credential constraints and staged decision gates.

## Change-control checklist

Before merging any FreeRADIUS-related change, confirm:

- [ ] Relevant 3.2.12 concept/module/configuration documentation has been reviewed.
- [ ] Applicable RFC and attribute semantics have been checked.
- [ ] Behavior is tested against the exact supported FreeRADIUS package version.
- [ ] Authentication, authorization and accounting effects are separately tested where relevant.
- [ ] Tenant isolation and NAS trust boundaries are tested.
- [ ] Unsupported or malformed requests fail safely.
- [ ] Configuration examples, deployment notes and frontend/API contracts are updated where affected.
- [ ] Any unresolved concept or version caveat is recorded rather than guessed.

## Primary reference

FreeRADIUS Server 3.2.12, Concepts:
https://www.freeradius.org/documentation/freeradius-server/3.2.12/concepts/index.html

The index covers Overview, AAA, NAS, RADIUS Server, Datastores, RADIUS Sessions, Session Messages, Processing, Protocols, LDAP authentication and Password Storage. Follow its links to the detailed version-pinned pages for the feature under development.
