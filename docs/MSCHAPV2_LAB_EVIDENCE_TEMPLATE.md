# MS-CHAPv2 Isolated Lab Evidence Template

## Status and authorization

Planning template for a disposable, synthetic, non-production Samba AD proof of concept only. Completing it does not authorize production authentication changes or enable CHAP/MS-CHAPv2/EAP.

- Run identifier:
- Operator:
- Date/time (UTC):
- Change/review reference:
- Explicit lab owner authorization:
- Lab teardown owner and target date:

**Hard stop:** Do not proceed if any VM can route to production NAS devices, subscriber networks, production directories, or a public RADIUS listener. Do not use real subscriber identities, passwords, domain names, machine accounts, secrets, or production certificates.

## 1. Topology and isolation evidence

| Component | VM name | OS/version | Architecture | Lab-only address | Snapshot ID |
|---|---|---|---|---|---|
| Tenant A Samba AD DC | | | | | |
| Tenant B Samba AD DC | | | | | |
| RADIUS node | | | | | |
| Test NAS/client | | | | | |

- [ ] Private/host-only network documented.
- [ ] No route to production/customer networks.
- [ ] No route to production AD or public RADIUS endpoints.
- [ ] Tenant A and Tenant B are independent domains.
- [ ] No domain trust exists between A and B.
- [ ] Firewall rules and DNS configuration exported with secrets removed.
- [ ] Pre-provisioning snapshots recorded.

Attach sanitized route tables, firewall policy and topology evidence. Never attach secret files, VM disks, password databases or machine credentials.

## 2. Exact package and host inventory

| Item | Observed version/path | Source/repository | SHA-256 or evidence reference |
|---|---|---|---|
| Ubuntu release | | | |
| Kernel | | | |
| Architecture | | | |
| FreeRADIUS | | | |
| FreeRADIUS source package | | | |
| Samba/winbind | | | |
| Samba source package | | | |
| ntlm_auth executable | | | |
| FreeRADIUS configuration path | | | |

- [ ] Package inventory captured before installation.
- [ ] Exact source package matches installed binaries.
- [ ] Repository package validation script passed.
- [ ] FreeRADIUS config check passed.
- [ ] Package source checksums and Debian patch inventory retained.
- [ ] No secrets included in reports or CI artifacts.

## 3. Synthetic identity and mapping fixtures

Use opaque fixture labels in evidence. Do not record passwords, NT hashes, SIDs, machine secrets or raw helper payloads.

| Fixture | Tenant | NAS fixture | Subscriber fixture | Authority fixture | Mapping state | Expected result |
|---|---|---|---|---|---|---|
| Positive A | A | | | A | Active | Accept only A |
| Positive B | B | | | B | Active | Accept only B |
| Cross-tenant | A | | | B | Mismatch | Reject |
| Duplicate mapping | A | | | A | Duplicate | Reject |
| Disabled mapping | A | | | A | Disabled | Reject |
| Revoked mapping | A | | | A | Revoked | Reject |

Confirm that identical visible usernames in A and B resolve to distinct immutable principals and that packet-supplied realm/domain/tenant attributes cannot select the authority.

## 4. Helper transport and process visibility

- [ ] Fixed executable path and fixed protocol selector documented.
- [ ] No packet-derived value is interpolated into shell text or argv.
- [ ] Challenge/response are delivered only through the reviewed bounded transport.
- [ ] /proc/<pid>/cmdline inspection confirms no challenge/response leakage.
- [ ] Process listing and environment inspection show no secret values.
- [ ] Requests are serialized per helper process, or an independently reviewed concurrency model is evidenced.
- [ ] Request and response size limits are enforced.
- [ ] Timeout and child-process cleanup are bounded.
- [ ] Raw stdout/stderr and helper diagnostics are discarded from logs.
- [ ] No plaintext Password field is sent.
- [ ] No session keys are requested unless a separate MPPE requirement and handling review is approved.

Record only sanitized command shape, process IDs if non-identifying, boolean assertions and evidence file hashes. Never record raw challenge, response, NT hash, session key, password, helper diagnostic output or SID.

## 5. Protocol correctness results

| Case | Expected | Observed | Pass/Fail | Evidence reference |
|---|---|---|---|---|
| RFC 2759 known-answer success | Accept | | | |
| RFC 2759 invalid response | Reject | | | |
| Malformed Base64 | Reject | | | |
| Malformed ASCII hex | Reject | | | |
| Challenge length other than 8 bytes | Reject | | | |
| NT response length other than 24 bytes | Reject | | | |
| Duplicate/ambiguous verdict | Reject | | | |
| Missing verdict or period terminator | Reject | | | |
| Unknown response field | Reject | | | |
| Helper timeout | Reject | | | |
| Helper non-zero exit | Reject | | | |
| Authority unavailable | Reject | | | |
| Disabled/locked principal | Reject | | | |

For Samba ntlm-server-1, challenge and NT response wire values must be Base64(ASCII-hex(binary)). Process exit status is not the per-request authentication verdict. Require exactly one explicit Authenticated: Yes for acceptance and a correctly terminated response.

## 6. Tenant-isolation and fail-closed results

| Case | Helper invoked? | Expected result | Observed result | Pass/Fail | Evidence reference |
|---|---|---|---|---|---|
| NAS A + Tenant A mapping | Yes, A only | Accept valid A | | | |
| NAS B + Tenant B mapping | Yes, B only | Accept valid B | | | |
| Unknown NAS | No | Reject | | | |
| Disabled NAS | No | Reject | | | |
| Forged tenant attribute | No authority switch | Reject or ignore per contract | | | |
| Forged realm/domain | No authority switch | Reject | | | |
| Missing mapping | No | Reject | | | |
| Duplicate mapping | No | Reject | | | |
| Cross-tenant mapping | No | Reject | | | |
| Helper timeout/outage | Bounded | Reject | | | |
| PAP request | Existing path | Existing PAP behavior unchanged | | | |

Any cross-tenant acceptance, helper invocation before trusted NAS/tenant resolution, fallback after verifier failure, or secret leakage is an immediate failure and blocks further testing.

## 7. Performance and recovery

Define budgets before running load tests.

- Predeclared p95 latency budget:
- Predeclared p99 latency budget:
- Target sustained requests/second:
- Peak concurrency:
- Maximum acceptable timeout/reject rate:
- Test duration:
- Recovery objective after authority outage:

| Metric | Observed | Budget | Pass/Fail | Evidence reference |
|---|---|---|---|---|
| p50 latency | | | | |
| p95 latency | | | | |
| p99 latency | | | | |
| Sustained requests/sec | | | | |
| Peak concurrency | | | | |
| Timeout/reject rate | | | | |
| CPU/memory | | | | |
| Recovery after outage | | | | |

Do not derive or relax budgets after observing results. Record the test generator, configuration, duration and sanitized raw metric export.

## 8. Production boundary verification

- [ ] PAP/Argon2id integration tests pass unchanged.
- [ ] CHAP remains disabled.
- [ ] MS-CHAPv2 remains disabled.
- [ ] EAP and EAP-MSCHAPv2 remain disabled.
- [ ] No production schema, API, credential field or FreeRADIUS policy changed.
- [ ] No production directory join, trust or account provisioning occurred.
- [ ] No helper secret or machine secret entered the repository, CI variables or artifacts.

## 9. Findings and sign-off

- Blocking findings:
- Non-blocking findings:
- Evidence artifact index and hashes:
- Security reviewer:
- RADIUS reviewer:
- Lab owner:
- Final POC outcome: Not run / Failed / Passed
- Follow-up issue references:

A passed lab establishes only the tested Samba package/OS/configuration combination for a non-production POC. It does not establish Windows AD compatibility or production readiness. Production design requires a separate threat review, operational design, password lifecycle decision, migration/re-enrollment plan, performance review and explicit approval.

## 10. Teardown confirmation

- [ ] Synthetic directory accounts and domains destroyed.
- [ ] VM snapshots and disks destroyed or retained under an approved isolated lab policy.
- [ ] Lab credentials and machine secrets revoked/destroyed.
- [ ] Temporary certificates and keys destroyed.
- [ ] Only sanitized reports and hashes retained.
- [ ] Teardown date and operator recorded.
