# MS-CHAPv2 External Verifier: Non-Production POC Plan

## Status and scope

**Planning and compatibility gate only. No verifier is enabled, no production credentials are used, and no production authentication behavior changes.**

The first candidate is FreeRADIUS 3.2 `rlm_mschap` delegating MS-CHAPv2 verification to Samba/winbind `ntlm_auth`. This uses the external identity authority and avoids adding NT hashes to the ISP RADIUS database.

The POC must run in an isolated lab with synthetic subscribers and a dedicated test directory/domain. It must not connect to a production domain controller, production NAS, production database, or production subscriber dataset.

PAP/Argon2id remains the only production-enabled method. CHAP, MS-CHAPv2, EAP and EAP-MSCHAPv2 remain disabled.

## 1. What the POC must prove

1. A RADIUS request is first bound to a tenant through the configured NAS source address and server-owned NAS record.
2. The subscriber is resolved inside that tenant. A server-owned mapping selects the external authority and immutable external principal.
3. The external domain and principal are never selected from NAS-supplied tenant IDs, User-Name realm/domain text, NAS-Identifier, Called-Station-Id, or other untrusted request attributes.
4. FreeRADIUS 3.2 invokes the exact pinned Samba/winbind verifier safely and returns Access-Accept only after an authoritative success.
5. Unknown, disabled, locked, expired, ambiguous, unmapped and cross-tenant identities fail closed.
6. Verifier timeout, process failure, malformed helper result, directory outage and trust failure never fall back to PAP, CHAP, a local NT hash, or another verifier.
7. The lab measures authentication latency and sustainable request rate, including verifier saturation and recovery after outage.
8. Logs, process inspection, metrics, CI output and diagnostic bundles do not disclose passwords, NT hashes, machine secrets or reusable challenge-response material.

## 2. Supported target and compatibility inventory before implementation

### Initial supported server baseline

The project's initial supported server profile is **Ubuntu Server 24.04 LTS (Noble), amd64**. This is the only OS/architecture combination to be treated as officially supported for the initial release. Ubuntu 22.04, other Ubuntu releases, Debian and non-amd64 architectures remain outside the support promise until each receives its own documented compatibility and integration test run.

The application database target is PostgreSQL 16 or newer. This does not imply that an arbitrary third-party PostgreSQL repository or package build is supported.

PR #153 CI on Ubuntu 24.04 amd64 installed FreeRADIUS and `freeradius-rest` `3.2.5+dfsg-3~ubuntu24.04.4`, plus Samba `samba-common-bin` and `winbind` `2:4.19.5+dfsg-4ubuntu9.12`. CI retrieved the matching FreeRADIUS source package and verified that its source changelog version equals the installed binary version. These are observations from that run, not approved immutable production pins or a promise that a clean host will resolve the same revisions. Package revisions can change as Ubuntu publishes security updates. CI now installs these native packages on `ubuntu-24.04`, records their exact installed versions as an artifact, checks that `rlm_rest.so` and `ntlm_auth` are present, and runs `freeradius -XC` against the package's default active configuration. A second isolated Ubuntu 24.04 image is then built using the exact FreeRADIUS package versions observed on that runner, and the project's REST/PAP policy integration harness is executed against the package-native configuration path (`/etc/freeradius/3.0`). This validates the custom PAP/REST policy against the selected package build. It does not prove that a domain is joined or that MS-CHAPv2 works. The tested release matrix must still record exact target-host versions and pass the full project policy/integration suite. Do not treat these package versions as immutable production pins.

Suggested evidence-collection commands on a clean Ubuntu 24.04 amd64 host:

```bash
. /etc/os-release
printf 'OS=%s %s (%s)\n' "$NAME" "$VERSION_ID" "$VERSION_CODENAME"
dpkg --print-architecture
apt-cache policy freeradius freeradius-config freeradius-rest freeradius-utils freeradius-common samba-common-bin winbind
sudo apt-get update
sudo apt-get install --no-install-recommends freeradius freeradius-config freeradius-rest freeradius-utils samba-common-bin winbind
freeradius -v
dpkg-query -W -f='${binary:Package} ${Version} ${Architecture}\n' freeradius freeradius-config freeradius-rest freeradius-utils freeradius-common samba-common-bin winbind
command -v ntlm_auth
ntlm_auth --help | head -n 20
```

The command list is an inventory aid, not an installer specification. Confirm package availability and dependency selection on the clean target before using it in automation. Capture the full `apt-cache policy` output and installed package manifest as build evidence. The repository CI job `ubuntu-24.04-radius-packages` performs the native package/config smoke test and uploads the inventory artifact. Separately run the project's custom REST policy and live integration tests against that exact installed package set.


Do not assume that a documentation version is available as a package on every supported distribution. For every target deployment profile, record and pin:

| Component | Required evidence |
|---|---|
| Operating system | Distribution, release, architecture and package repository |
| FreeRADIUS | Exact package version, build options, binary path and active config path |
| Samba | Exact package version and package source |
| Winbind | Exact version, service name, runtime user/group and service health |
| `ntlm_auth` | Absolute binary path, version/help output and supported helper options |
| Domain authority | Samba AD DC or Windows AD, domain/forest functional level and trust topology |
| Runtime permissions | Required winbind socket paths, ownership, group membership and least-privilege access |
| NAS | Model, firmware, MS-CHAPv2/MPPE behavior and test method |

The project's FreeRADIUS 3.2.12 reference standard remains authoritative for configuration semantics, but the Ubuntu 24.04 repository package is the initial deployment candidate and is version 3.2.5 at the currently observed repository revision. This version difference must be explicitly tested against the project's 3.2.12 engineering reference. Do not assume 3.2.5 and 3.2.12 are interchangeable. The POC must record the exact package available on the target and must not silently substitute FreeRADIUS 4.0 or an unverified 3.2 build. If the supported Ubuntu package cannot pass the configuration and integration gates, the POC is blocked and the supported packaging strategy must be revisited rather than silently using an untested external package.

Samba's `ntlm_auth` documentation states that many operations require `winbindd` to be running and that some operations require access to the protected `winbindd_privileged` directory. Do not grant world access to that directory. Record the exact service and permission requirements from the selected package.

## 3. Tenant-safe external identity contract

The eventual application-owned mapping must represent:

- tenant ID;
- subscriber ID;
- external authority ID;
- immutable external principal identifier (for example, a directory object SID);
- canonical external username;
- canonical external domain/realm;
- mapping state and lifecycle timestamps.

Required invariants:

- The mapping is created and changed only through an authorized server-side workflow.
- The external authority and principal are resolved only after the NAS source address has been matched to a trusted NAS record and tenant.
- The mapping must belong to the same tenant as the resolved subscriber.
- The immutable principal identifier is unique within its external authority; duplicate and ambiguous mappings are rejected.
- A packet-supplied realm/domain is not an authority selector. It may be checked for consistency, but never used to choose the verifier.
- Username normalization is deterministic and documented. Case folding, separator handling, Unicode normalization and aliases must not merge distinct principals.
- Deleting, disabling, transferring or offboarding a subscriber revokes or disables the mapping through an audited lifecycle operation.
- A stale or unavailable mapping fails closed.

The POC may use a static, reviewed fixture to demonstrate this contract. It must not introduce a production database migration or pretend that a fixture is a production identity-management workflow.

### Tenant isolation scenarios

Use at least two synthetic tenants and deliberately create:
- the same visible username in both tenants;
- different external domains/authorities;
- an attempt to submit tenant A's username through tenant B's NAS;
- a request with a forged `DOMAIN\\username` or `user@domain` realm;
- duplicate external principal mappings;
- a disabled or stale mapping.

Only the trusted NAS-to-tenant resolution and server-owned subscriber mapping may select the external principal.

## 4. FreeRADIUS and helper integration decision

The preferred first experiment remains the package-native `rlm_mschap` integration, but the exact Ubuntu 24.04 source review now narrows what that means. In FreeRADIUS `3.2.5+dfsg-3~ubuntu24.04.4`, the normal `AUTH_NTLMAUTH_EXEC` authentication branch invokes the configured helper through `radius_exec_program` and expects an `NT_KEY:` response. The normal authentication branch does not implement Samba's `ntlm-server-1` stdin/stdout protocol. A separate pipe-based `ntlm-change-password-1` path is present for password changes only. Therefore native `rlm_mschap` support for `ntlm-server-1` MS-CHAP authentication is not established. Do not build or enable a custom verifier until the process-execution semantics, identity handoff and isolated lab gates have been reviewed.

### Security review finding: verifier input transport

The first helper review identifies a security gate that must be resolved before selecting the native `rlm_mschap` integration:

- The Samba 4.19 `ntlm_auth` manual documents the `ntlm-server-1` stdio protocol specifically for RADIUS MS-CHAP/MS-CHAPv2 integrations. It carries username, domain, challenge and response fields over the helper's standard input. User-controlled values that can contain newlines must be Base64 encoded using the protocol's encoded-value form.
- The exact Ubuntu Noble package source reviewed in PR #153 through #156 shows that normal MS-CHAP authentication selects `AUTH_NTLMAUTH_EXEC`, calls `radius_exec_program` with the configured `ntlm_auth` command, and expects an `NT_KEY:` output line. The ordinary authentication path does not speak Samba's `ntlm-server-1` stdin/stdout protocol.
- The same module contains a pipe-based `ntlm-change-password-1` helper path for MS-CHAP password changes. That is a different operation and is not evidence of stdio verifier support.
- The matching `src/main/exec.c` implementation parses the configured command into `argv[]`, expands each argument, and launches the child with `execve(argv[0], argv, envp)`. Therefore, if a configured `ntlm_auth` template expands MS-CHAP challenge or NT-response values into `--challenge` / `--nt-response` arguments, those values are present in the child process argument vector and can be exposed through process inspection such as `/proc/<pid>/cmdline`. Argument escaping does not remove them from argv. This confirms the process-argument exposure risk for that command-template design.
- Do not approve a command-line `--challenge` / `--nt-response` invocation for this project. Native `rlm_mschap` support for Samba's `ntlm-server-1` authentication protocol is not established. If the normal helper path cannot satisfy process-inspection secrecy and server-resolved identity binding, stop and review a narrowly scoped fixed-protocol adapter using stdin/stdout, strict field framing, Base64 for untrusted text, bounded input/output and a fixed helper path. Do not build a shell command from request data.
- The server-resolved canonical username/domain must be injected from trusted mapping state, never parsed as the authority selector from packet `User-Name`. Prove this with both synthetic domains and forged realm tests.

This is a documented design gate, not a claim that the native module supports the stdio protocol. Current upstream FreeRADIUS documentation is useful for understanding the module's username expansion behavior, but the exact installed 3.2.5 package source/configuration is authoritative for the POC.

Sources:
- Samba 4.19 `ntlm_auth(1)`: https://www.samba.org/samba/samba/docs/4.19/man-html/ntlm_auth.1.html
- FreeRADIUS MS-CHAP module guide: https://github.com/FreeRADIUS/freeradius-server/blob/master/doc/antora/modules/howto/pages/modules/mschap/index.adoc

The POC must verify against the exact selected FreeRADIUS package:

- supported `mschap` module configuration fields and expansion syntax;
- the exact `ntlm_auth` command behavior and timeout control;
- whether `--allow-mschapv2` is required by the selected directory configuration;
- whether `--request-nt-key` and MPPE key return are required by the tested NAS;
- how the server-owned mapped principal/domain is supplied without trusting packet realm/domain data;
- how helper command arguments and challenge-response values appear to local processes and diagnostics;
- the process exit/result mapping for success, bad password, unknown user, disabled account, unavailable domain controller and helper failure.

Do not copy a generic upstream command template directly into production. FreeRADIUS examples contain request-derived username expansions; this project requires the tenant-safe mapping above to be proven first. Never pass a subscriber plaintext password to `ntlm_auth` on the MS-CHAPv2 path.

Samba also documents a stdio helper protocol named `ntlm-server-1`, with fields such as `Username`, `NT-Domain`, `LANMAN-Challenge` and `NT-Response`. Its documentation warns that user-controlled values containing newlines must be safely encoded. This is a candidate for a separately reviewed adapter only, not an assumption that FreeRADIUS `rlm_mschap` natively speaks that protocol.

### Package-documentation finding: native transport remains unproven

The published FreeRADIUS `rlm_mschap` module reference documents an `ntlm_auth` command template containing `--username`, `--challenge` and `--nt-response` arguments. That confirms the conventional configuration shape, but the live documentation is not a substitute for inspecting the exact Ubuntu Noble source package and installed binary. It does not document native consumption of Samba's `ntlm-server-1` stdin/stdout protocol.

Consequently, the stdio protocol remains an adapter candidate, not a supported native `rlm_mschap` mode. The lab must obtain the exact source package corresponding to the installed FreeRADIUS package, inspect the module implementation and packaged examples, and then run a process-visibility test on the exact installed build. Until that evidence exists, no helper invocation is approved. Do not infer safety from a successful ordinary MS-CHAPv2 authentication test.

The current public module reference also exposes username/domain-related expansions, so the lab must demonstrate that server-resolved identity is supplied independently of untrusted packet realm parsing. If that cannot be proved without modifying upstream behavior unsafely, stop the native-integration path.

Reference for the documented command template: https://www.networkradius.org/doc/current/raddb/mods-available/mschap.html

## 5. Isolation and operational controls

- Dedicated lab VM/network and synthetic domain only.
- No production database, subscriber passwords, NAS shared secrets or domain credentials.
- Separate test accounts per tenant; no shared privileged identity.
- Dedicated unprivileged FreeRADIUS/helper runtime identity.
- Restrict winbind privileged socket access to the minimum required service identity.
- Fixed executable path; no shell interpolation or request-controlled executable/argument fragments.
- Bounded helper execution time, concurrency, queue depth, output size and process resources.
- No password, NT hash, machine secret, challenge, response, or MPPE key in application logs, FreeRADIUS logs, helper logs, traces, metrics labels or CI artifacts.
- No production debug mode. Lab debug logs must be reviewed for secret leakage before being attached to CI.
- Verifier outage is a hard reject/fail-closed condition, not an invitation to retry indefinitely.
- No automatic failover to PAP or a different authentication method.

## 6. Test matrix and acceptance criteria

| Scenario | Expected result |
|---|---|
| Correct synthetic MS-CHAPv2 credentials | Access-Accept only when external authority confirms success |
| Incorrect password | Access-Reject |
| Unknown external principal | Access-Reject |
| Disabled, locked or expired account | Reject or explicitly documented directory policy result; never accept |
| Missing or duplicate identity mapping | Fail closed |
| Cross-tenant identity mapping | Fail closed; no external lookup under the wrong tenant |
| Forged NAS tenant/domain/realm attributes | Cannot change tenant or external principal selection |
| External authority unavailable | Fail closed within the configured timeout |
| Helper missing, non-zero unexpected exit, malformed output | Fail closed; no fallback |
| Helper timeout or concurrency exhaustion | Bounded failure; service remains responsive |
| PAP request during POC | Existing production PAP/Argon2id behavior remains unchanged |
| CHAP/EAP/EAP-MSCHAPv2 request | Remains rejected |
| Valid/invalid RFC 2759 vectors | Match known-answer expectations |
| MPPE key handling | Tested only if required by the selected NAS; no key leakage |
| Verifier recovery | Authentication resumes without stale success state or retry storm |

Performance evidence must include p50, p95 and p99 latency, sustained requests per second, peak concurrency, timeout/reject rate, CPU/memory use and recovery after a controlled domain outage. Establish an explicit latency budget before load testing; do not invent a target after observing results.

The POC is successful only if all security and correctness cases pass, the target package matrix is pinned, and operational performance is acceptable for the intended NAS population. A successful lab POC is not production approval.

## 7. Password and account lifecycle boundary

For the POC, synthetic directory accounts are provisioned manually through the lab's documented process. No production password synchronization is implemented.

Before production design, decide which system is authoritative for subscriber password changes. If the external directory is authoritative for MS-CHAPv2 while the application stores Argon2id for PAP, password creation/reset must coordinate both systems with explicit partial-failure recovery, audit, retry, disablement and reconciliation. A PostgreSQL transaction cannot make a remote directory update atomic.

Existing Argon2id hashes cannot be backfilled into the external directory or converted into NT hashes. Existing subscribers would need an explicit password reset/re-enrollment or a separately approved migration path.

## 8. Explicit non-goals

This POC plan does not:
- enable MS-CHAPv2, CHAP, EAP or EAP-MSCHAPv2 in production;
- change the production FreeRADIUS policy fragment;
- add an NT hash, plaintext password or reversible credential field;
- add a database migration or subscriber API;
- change the PAP/Argon2id verifier;
- update `GET /radius/capabilities`;
- perform production directory joins, trust changes or account provisioning;
- approve the external verifier for production.

## 9. References

- FreeRADIUS 3.2.12 Concepts and project engineering standard: https://www.freeradius.org/documentation/freeradius-server/3.2.12/concepts/index.html
- FreeRADIUS MS-CHAP module guidance: https://github.com/FreeRADIUS/freeradius-server/blob/master/doc/antora/modules/howto/pages/modules/mschap/index.adoc
- Samba `ntlm_auth(1)` helper protocols and operational requirements: https://www.samba.org/samba/docs/current/man-html/ntlm_auth.1.html
- RFC 2759, Microsoft PPP CHAP Extensions, Version 2: https://www.rfc-editor.org/rfc/rfc2759
- RFC 3079, Deriving Keys for use with Microsoft Point-to-Point Encryption: https://www.rfc-editor.org/rfc/rfc3079

## 10. Next decision

The initial OS decision is recorded: Ubuntu Server 24.04 LTS (Noble), amd64 only. Samba AD is selected as the first non-production authority, with two independent synthetic domains and no trust. The tenant-safe mapping contract is specified in [Tenant-Safe External Principal Mapping Contract](EXTERNAL_PRINCIPAL_MAPPING_CONTRACT.md). CI has now recorded exact Ubuntu FreeRADIUS 3.2.5 and Samba 4.19.5 package/source evidence, including the normal MS-CHAP authentication path, the distinct password-change path, helper input/output fields and the two-stage Base64-of-ASCII-hex encoding. The next step is runtime validation on a clean, isolated three-VM lab: prove helper behavior, process visibility, server-resolved principal handoff, tenant isolation, timeout handling and any required MPPE key behavior. The static source evidence does not authorize a production helper or enable MS-CHAPv2.


## Test-only stdio framing harness

`tests/test_ntlm_server_1_protocol_contract.py` validates the request envelope described by Samba's `ntlm-server-1` helper documentation. It Base64-encodes all dynamic fields, rejects malformed challenge/response lengths, tests newline injection and verifies that a mock child receives request data on stdin rather than command-line arguments. The harness is deliberately test-only: it does not implement RFC 2759 cryptography, parse real Samba authentication results, invoke winbind or enable a verifier. A successful unit test is not evidence of compatibility with the installed Samba package. The isolated three-VM lab remains mandatory.


The mock process boundary tests also verify that helper denial, unexpected exit status and timeout all fail closed. Child stdout/stderr are captured and discarded by the test harness; no helper diagnostic text is returned to the caller. This remains a test-only model, not a production helper runner.


## 11. Exact Ubuntu 24.04 FreeRADIUS 3.2.5 source review

The CI source-inspection artifact for the Ubuntu 24.04 amd64 package set records binary and source version `3.2.5+dfsg-3~ubuntu24.04.4`. The report and Debian patch-series inventory are retained as the workflow artifact `ubuntu-24.04-freeradius-source-transport-inspection` from the successful PR #159 workflow.

The manual source review establishes the following distinctions:

1. The normal `AUTH_NTLMAUTH_EXEC` authentication path in `src/modules/rlm_mschap/rlm_mschap.c` calls `radius_exec_program(..., inst->ntlm_auth, ...)` and expects an `NT_KEY: ` response. It does not use the stdio helper exchange.
2. The `radius_exec_program` / `radius_start_program` path in `src/main/exec.c` expands the configured command into `argv[]` and calls `execve(argv[0], argv, envp)`. Consequently, any challenge/response values expanded into the configured command arguments are exposed in the child argument vector. This route is rejected for this project's security requirements.
3. The source does contain a stdin/stdout helper exchange, but the inspected call is explicitly the MS-CHAPv2 **password-change** path using `ntlm-change-password-1`. It is not evidence that `rlm_mschap` supports Samba's `ntlm-server-1` protocol for normal MS-CHAPv2 authentication.
4. The module's `ntlm_auth_timeout` bounds the normal external-command path, but does not alter the argv exposure or establish a safe stdio authentication adapter.

**Conclusion:** exact Ubuntu 24.04 package source confirms the existing command-based authentication path is unsuitable when dynamic challenge/response values are interpolated into command arguments. The stdio password-change implementation cannot be repurposed or described as native `ntlm-server-1` authentication support. A separate fixed-protocol adapter or another supported integration design must be evaluated in the isolated lab. No adapter is approved or implemented by this source review.

This is source-level evidence for the package version above, not a runtime Samba interoperability result. Repeat the inspection for every supported package build and retain its source checksum report.


## 12. Exact Samba helper source review

The Ubuntu 24.04 amd64 CI source artifact for PR #162 matched the installed `samba-common-bin` and `winbind` packages at `2:4.19.5+dfsg-4ubuntu9.12`. The package source registers `ntlm-server-1` and `ntlm-change-password-1` as separate helper handlers.

The exact `manage_ntlm_server_1_request` implementation confirms:

- It accepts `Username`, `NT-Domain`, `Full-Username`, `LANMAN-Challenge`, `LANMAN-Response`, `NT-Response`, and optional session-key request flags. It also accepts a plaintext `Password` field for legacy use. This project must never send that field.
- A period line terminates one request. The helper emits an explicit `Authenticated: Yes` or `Authenticated: No` result and then a period response terminator. Error responses can include diagnostic text; callers must discard raw output and never log it.
- The source validates an 8-byte LANMAN challenge and at least 24 bytes of NT response. The project adapter contract remains stricter for MS-CHAPv2: exactly 8 and 24 bytes respectively.
- `User-Session-Key` and `LANMAN-Session-Key` are emitted only when requested and available. Do not request or persist these key values unless a separately approved MPPE requirement proves they are needed. Treat any returned key as secret material.
- The helper clears request state after the period terminator. A caller must still serialize requests per helper process and verify exact packaged runtime behavior.

The test-only response contract accepts only one explicit `Authenticated: Yes` status, a final period, known response fields and correctly shaped optional key values. It returns a boolean only and never returns diagnostic strings or key bytes. Process exit status is tested separately as a lifecycle result, not as an authentication verdict. This parser is not a production helper client and does not prove runtime interoperability.

Official protocol reference: https://www.samba.org/samba/docs/current/man-html/ntlm_auth.1.html


## 13. Wire encoding clarification

The exact Samba 4.19.5 source review shows that the helper Base64-decodes each `::` value first, then parses `LANMAN-Challenge` and `NT-Response` as hexadecimal text. Therefore the wire value for those fields must be Base64 of the ASCII hexadecimal representation, not Base64 of the raw binary challenge/response. The test-only request builder and parser now enforce this two-stage encoding and the strict MS-CHAPv2 lengths. This correction is test-contract only; no production adapter exists.
