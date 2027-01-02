# Samba AD Isolated Verifier Lab Plan

## Status and safety boundary

**Planning/runbook only. This document does not authorize runtime code, schema changes, production policy changes, production directory joins or use of production credentials.**

Selected first lab authority: **Samba Active Directory Domain Controller**. The lab is disposable, synthetic and isolated. Production subscriber authentication remains PAP with Argon2id. CHAP, MS-CHAPv2, EAP and EAP-MSCHAPv2 remain disabled in production.

## 1. Why Samba AD first

- The initial supported RADIUS host baseline is Ubuntu Server 24.04 LTS amd64.
- CI has confirmed availability of Ubuntu Noble Samba/winbind packages and the `ntlm_auth` executable. It has **not** validated domain provisioning, domain join, trust, or MS-CHAPv2 verifier behavior.
- Samba AD allows a reproducible lab without requiring a Windows Server licence or production directory access.
- Windows AD remains a separate future compatibility target. Samba results must not be represented as Windows AD certification.

## 2. Lab topology

Use **three disposable VMs**, preferably on a host-only/private virtual network. The two directory controllers must be independent and have no trust relationship. A separate RADIUS node is required so package and helper experiments cannot alter either authority:

| Component | Suggested lab identity | Purpose |
|---|---|---|
| Samba AD DC | `ad-a.lab`, `A.LAB` | Tenant A synthetic authority |
| Samba AD DC | `ad-b.lab`, `B.LAB` | Tenant B synthetic authority |
| RADIUS test node | Ubuntu Server 24.04 LTS amd64 | FreeRADIUS package and helper experiments |
| Test NAS/client | Container or isolated test tool | Sends controlled synthetic RADIUS requests |

Use separate DCs for the two tenants to make authority isolation explicit. Do not create a trust between them. The RADIUS node must not be exposed to the public Internet for this experiment. Use documentation-only IP ranges from RFC 5737 in fixtures; choose private lab addresses for actual VM networking.

The lab must not route to production NAS devices, customer networks, production AD, or the public RADIUS listener. Do not reuse production domain names, usernames, passwords, secrets, certificates or machine accounts.

## 3. Version and host evidence

Before provisioning either DC or joining any lab member:

1. Build a clean Ubuntu Server 24.04 LTS amd64 RADIUS test node.
2. Capture OS release, architecture, apt repository candidates and installed package versions.
3. Install only the packages required for the experiment from the supported Ubuntu repositories.
4. Record `freeradius`, `freeradius-rest`, `freeradius-utils`, `samba-common-bin` and `winbind` versions, plus the resolved path and version output for `ntlm_auth`.
5. Run the repository's Ubuntu package validation script and preserve its output with secrets removed.
6. Record the active FreeRADIUS configuration path and successful config-check output.

CI package inventory is a baseline, not a production pin. PR #153 CI most recently installed FreeRADIUS `3.2.5+dfsg-3~ubuntu24.04.4` and Samba/winbind `2:4.19.5+dfsg-4ubuntu9.12` on Ubuntu 24.04 amd64, and retrieved the exact matching FreeRADIUS source package. These are observations from that CI run, not immutable pins or a promise that a clean host will resolve the same revisions. Verify the actual clean host and preserve its package/source evidence.

## 4. Synthetic directory fixture

Create only disposable test identities:

- Domain A: `A.LAB`, test user `alice`, synthetic SID ending in `-1101`.
- Domain B: `B.LAB`, test user `alice`, a different synthetic SID ending in `-1101`.
- Use unrelated, randomly generated lab-only passwords. Store them in the VM secret store or a local protected file with restrictive permissions; never commit them or paste them into chat.
- Create a dedicated low-privilege test account only if the selected Samba helper workflow requires one. Prefer machine-account-based local verification when supported and documented.
- Keep each domain's credentials, machine secrets and backup material separate.

Do not assume that `ntlm_auth` accepts an object SID as a direct verifier input. The SID is the immutable mapping anchor; the Samba helper may require a canonical account name and domain context. The mapping layer must resolve those values server-side and prove they refer to the same object before invocation.

## 5. Protocol and helper research gate

Before writing an adapter or changing FreeRADIUS configuration:

1. Read the installed package's `ntlm_auth --help` and the matching Samba manual page.
2. Inspect the installed FreeRADIUS 3.2.5 `rlm_mschap` module documentation and packaged configuration examples.
3. Determine exactly how the module supplies username, domain, challenge and response to the helper.
4. Determine whether the native module can consume a server-resolved canonical principal independently of packet-derived realm/username parsing.
5. Inspect the exact helper invocation transport. The Ubuntu 24.04 package-matched source review in PR #153/#154 found that the normal `AUTH_NTLMAUTH_EXEC` authentication branch calls `radius_exec_program` with the configured `ntlm_auth` command and expects an `NT_KEY:` response. It does not use Samba's `ntlm-server-1` stdin/stdout protocol for ordinary MS-CHAP authentication. A separate pipe-based `ntlm-change-password-1` helper path exists for password changes only and must not be mistaken for verifier support. The exact matching `src/main/exec.c` source parses the configured command into `argv[]`, expands each argument and launches the child using `execve(argv[0], argv, envp)`. If the configured `ntlm_auth` template places expanded challenge/response values in arguments, they are visible in child argv and can be read through process inspection. Do not use that command-template design for this project.
6. Run `scripts/inspect_freeradius_source_transport.sh` on the clean Ubuntu package host. It retrieves the exact source version matching the installed `freeradius` binary, records the Debian patch series and source archive checksums, and indexes contextual references from both `rlm_mschap` and FreeRADIUS process-execution utilities. Preserve the generated report as CI evidence. Manually inspect the source and patches; the index is not a compatibility verdict.
7. Capture a sanitized process-visibility test showing that challenge/response values do not appear in `/proc/<pid>/cmdline`, process listings, logs or artifacts.
8. Verify the helper's exit status, output format, timeout behavior, domain-unavailable behavior, locked/disabled-user behavior and concurrency limits.
9. Use RFC 2759 known-answer vectors to validate the cryptographic test harness independently of the directory integration. Use a reviewed implementation or published vectors; do not create a custom production cryptographic implementation for this test.
10. Run the test-only `tests/test_ntlm_server_1_protocol_contract.py` framing suite. It checks Base64 field framing, newline-injection resistance, bounded request size, the final period terminator, stdin/argv separation, nonzero helper exits, timeout behavior and stderr non-disclosure using mock children. It is not a Samba compatibility test and does not implement cryptography.
11. Prove the required MPPE key behavior only if the intended RADIUS use case requires it; do not infer it from a successful password check.

No shell command may be constructed from packet attributes. Do not interpolate `User-Name`, realm, NAS metadata or any packet field into a shell command. If native `rlm_mschap` cannot accept the server-resolved identity safely, stop. Design and review a narrowly scoped adapter with fixed executable path, argument separation, strict input validation, bounded output and process limits before implementation.

Do not treat the public/current FreeRADIUS module documentation as proof of behavior in Ubuntu's packaged 3.2.5 build. Record the exact source package version, source archive checksums, Debian patch series, module configuration and sanitized test output. The conventional command template is a security warning, not an approved integration. The CI source-inspection report is an index for human review, not proof that native `rlm_mschap` supports stdio or that a helper invocation is safe.

## 6. Tenant-isolation acceptance sequence

Use the contract in [EXTERNAL_PRINCIPAL_MAPPING_CONTRACT.md](EXTERNAL_PRINCIPAL_MAPPING_CONTRACT.md) as the source of truth.

Required positive cases:

- NAS A + `alice` resolves only Tenant A, Authority A and principal A.
- NAS B + `alice` resolves only Tenant B, Authority B and principal B.
- A valid synthetic verifier success can accept only the matching tenant's request.

Required negative cases:

- Unknown, disabled or ambiguous NAS never invokes a helper.
- Forged tenant identifiers, `NAS-Identifier` and `Called-Station-Id` never alter tenant resolution.
- A forged `B.LAB` realm on NAS A is rejected and never switches authority.
- Missing, duplicate, disabled, revoked, stale or cross-tenant mapping never invokes a helper.
- A principal mapped to another subscriber under the same authority is rejected by integrity constraints.
- Timeout, helper failure, malformed output, authority outage, locked/disabled account and concurrency exhaustion always reject.
- No verifier failure may fall back to PAP, a local NT hash or another authority.
- The same visible login in two tenants must not leak the other tenant's mapping or existence.

Every test must assert the resolved opaque IDs, helper invocation count, result and absence of secret-bearing log output.

## 7. Cleanup and recovery

- Snapshot each disposable VM before domain provisioning and before domain join.
- Keep a written record of lab-only DNS, hostnames and private network settings.
- On completion, export only sanitized test reports and package inventories.
- Destroy the lab domains, VMs, machine accounts, credentials and snapshots when no longer needed.
- Do not copy lab machine secrets or password databases into the application repository or production backups.

## 8. Exit criteria

The lab plan is not complete until all of the following are evidenced:

- Clean Ubuntu Server 24.04 LTS amd64 package inventory and active FreeRADIUS config validation.
- Two independent synthetic Samba AD authorities with no trust relationship.
- Documented, package-matched helper invocation semantics and safe identity handoff.
- All tenant-isolation and fail-closed acceptance tests pass.
- Logs, metrics and audit output contain no passwords, challenge/response material, SIDs or machine secrets.
- A security review confirms no packet-controlled command, realm or authority selection.
- Production PAP-only behavior remains unchanged and its integration suite stays green.

Passing this lab is evidence for a non-production Samba AD POC only. It is not production approval and does not establish Windows AD compatibility.


## 9. Package-source evidence and transport interpretation

The successful Ubuntu 24.04 amd64 CI inspection recorded FreeRADIUS binary/source package version `3.2.5+dfsg-3~ubuntu24.04.4`. Review of the exact source distinguishes two different code paths:

- Normal MS-CHAP authentication configured with `ntlm_auth` uses `radius_exec_program`; the shared executor expands the configured command to `argv[]` and launches it with `execve`. Challenge/response interpolation into this command therefore exposes those values in the child argument vector and is not acceptable for this project.
- The stdin/stdout exchange in `rlm_mschap.c` is specifically the MS-CHAPv2 password-change helper path (`ntlm-change-password-1`). It does not establish support for `ntlm-server-1` in the normal authentication path.

Do not treat the mock `ntlm-server-1` framing tests as proof that the packaged `rlm_mschap` can speak that protocol. The lab must evaluate a separate fixed-protocol adapter or another integration design, including process visibility, principal handoff, timeout and output validation. No command-line challenge/response invocation is approved.


## 10. Exact Samba source inspection (PR #162 merged; follow-up protocol gates #163–#165 merged)

The Ubuntu 24.04 CI package job now retrieves the exact source package matching installed `samba-common-bin` and `winbind` binaries. It records binary/source versions, Debian patch series, source archive SHA-256 checksums, and focused excerpts from `source3/utils/ntlm_auth.c` for both `manage_ntlm_server_1_request` and `manage_ntlm_change_password_1_request`. This is static package evidence only. Review accepted input fields, output framing, success/denial semantics, session-key behavior and privileged winbind access before accepting any adapter design.


## 11. Exact Samba 4.19.5 helper protocol findings

The Ubuntu 24.04 amd64 CI source package matched `samba-common-bin` and `winbind` version `2:4.19.5+dfsg-4ubuntu9.12`. In its `source3/utils/ntlm_auth.c`, the protocol table maps `ntlm-server-1` and `ntlm-change-password-1` to separate handlers.

The normal `ntlm-server-1` handler accepts identity fields, the 8-byte LANMAN challenge and the NT response, and also supports a legacy plaintext `Password` input. Never send `Password`. It emits `Authenticated: Yes/No`, optional error text, optional session-key fields when explicitly requested, and a period terminator. The caller must treat diagnostics as untrusted sensitive output and discard them. Session keys must not be requested unless MPPE requirements are separately approved.

Samba's parser accepts an NT response of at least 24 bytes; our MS-CHAPv2 boundary deliberately requires exactly 24 bytes. Requests must use Base64 for dynamic fields, use only server-resolved tenant/domain/principal metadata, and be serialized per helper process. The test-only response parser requires an explicit success verdict, validates optional key field shapes without returning their contents, and rejects malformed or ambiguous output. It is not a production adapter or runtime compatibility test.


The wire encoding is two-stage for binary protocol values: encode the challenge and NT response as ASCII hex first, then Base64-encode that text for the `Parameter:: Base64` form. Base64-encoding the raw binary challenge/response directly is incompatible with the exact Samba parser. The test harness now asserts this exact representation and rejects malformed hex strings.


## 12. Static source gate completed, runtime lab still required

The static source gate is complete for the CI package versions recorded in PRs #161 and #162: FreeRADIUS `3.2.5+dfsg-3~ubuntu24.04.4` and Samba `2:4.19.5+dfsg-4ubuntu9.12`. PRs #163 and #164 add test-only response validation and the exact Base64-of-ASCII-hex request encoding. This does not satisfy the runtime exit criteria in Section 8. The next gate still requires a clean isolated three-VM topology and proof of helper process behavior, output handling, principal mapping, tenant isolation, timeout and MPPE requirements if applicable.
