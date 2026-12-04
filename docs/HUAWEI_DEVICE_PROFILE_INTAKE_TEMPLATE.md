# Huawei Device Profile Intake and Acceptance Template

Use one completed copy per physical product and software/firmware release. A BNG and an OLT must have separate profiles. Do not treat a family name such as "Huawei BNG" or "Huawei OLT" as a compatibility identity.

This template is an intake and evidence record. It does not authorize device access or establish support until the required evidence and lab gates are complete.

## 1. Device identity

| Field | Value |
|---|---|
| Device role | BNG / OLT |
| Product family | |
| Exact commercial model | |
| Chassis / shelf | |
| Main control board | |
| Forwarding / service board | |
| Line card / PON board | |
| Hardware revision | |
| Serial number | Store in restricted inventory only; do not commit |
| Software / VRP version | |
| Patch / SPH / build identifier | |
| BootROM / firmware version, if relevant | |
| Lab device or production device | Lab only for initial validation |
| Evidence collection date (UTC) | |
| Engineer / change ticket reference | |

Do not place management IPs, usernames, passwords, SNMP keys, private keys, customer identifiers or unredacted configuration in this file or in Git.

## 2. Management plane and transport

Record only transports that are enabled and supported by the exact device release.

| Transport | Enabled? | Version / capability evidence | Decision |
|---|---|---|---|
| NETCONF over SSH | | | Use / reject / not available |
| SNMPv3 authPriv | | | Use / reject / not available |
| HTTPS northbound API | | | Use / reject / not available |
| Fixed read-only SSH CLI | | | Use / reject / not available |
| Vendor NMS / EMS northbound API | | Product and API version | Use / reject / not available |

- SSH host-key fingerprint (public fingerprint only):
- TLS server certificate issuer / fingerprint (public metadata only):
- SNMPv3 security level: must be authPriv for an SNMP integration.
- Read-only account / role name (name only, no credential):
- Device-side authorization evidence:
- Network ACL / management-plane restriction evidence:

Reject Telnet, plain HTTP, SNMPv1/v2c, SNMP write communities, unverified SSH host keys, disabled TLS verification and shared administrator accounts.

## 3. NETCONF and YANG evidence

Complete this section when NETCONF/YANG is selected.

- NETCONF server capability exchange captured: Yes / No
- Base NETCONF version:
- YANG library capability advertised: Yes / No
- Exact supported module inventory captured: Yes / No
- Official product/version YANG package filename:
- Official source / support portal reference:
- Package release / revision:
- Package SHA-256:
- Package retrieval date:
- Package license / redistribution restrictions reviewed: Yes / No

| Required operational domain | Module name | Revision | Namespace | Data path / RPC | Read-only proof | Fixture |
|---|---|---|---|---|---|---|
| BNG subscriber sessions | | | | | | |
| OLT ONU/ONT inventory | | | | | | |
| PON port inventory/state | | | | | | |
| Optical metrics | | | | | | |
| Alarms | | | | | | |
| Device/board health | | | | | | |

Do not invent module names, namespaces, paths, list keys or RPC names. Copy them from the exact downloaded package and verify against the device's advertised capability set and a live read-only response. A module present in a software package is not proof that the running device supports or enables it.

## 4. SNMPv3 and MIB evidence

Complete this section when SNMPv3 is selected.

- SNMP engine ID recorded (restricted inventory):
- Security level: authPriv
- Authentication protocol supported:
- Privacy protocol supported:
- VACM group and read-only view reviewed: Yes / No
- Write access explicitly absent: Yes / No
- Exact official product/version MIB package:
- Package SHA-256:
- MIB retrieval date:

| Operational domain | MIB module / revision | Exact OID | Syntax / units | Access | Device response fixture |
|---|---|---|---|---|---|
| Chassis / board health | | | | read-only | |
| PON port state | | | | read-only | |
| ONU/ONT inventory | | | | read-only | |
| Optical RX/TX | | | | read-only | |
| Alarm inventory | | | | read-only | |

Do not use guessed OIDs or an OID copied from another product family. Confirm each OID against the official MIB package and a real device response. Keep the VACM view restricted to the exact required subtree(s). SNMP SET must remain unavailable to the adapter account.

## 5. Fixed CLI evidence (only if no suitable read API exists)

- Official command reference title and release:
- Exact fixed command:
- Operational-only command classification:
- Output format and locale:
- Pagination / terminal-width behavior:
- Device-side command authorization proving configuration mode is denied:
- Sanitized fixture filename and SHA-256:
- Parser tests for empty, populated, truncated and malformed output:

No user input may be interpolated into a command. Do not implement a generic terminal, command runner or shell. Reject any command that enters configuration mode or can mutate service state.

## 6. Normalization and semantics

### BNG session profile

| Source field | Normalized contract field | Source semantics | Timezone / unit | Missing-field behavior |
|---|---|---|---|---|
| Device session identifier | session_id | | | |
| Subscriber login / identity | tenant-resolved subscriber_id | Lookup input only | N/A | Fail closed |
| Session state | state | | | |
| Session start | started_at | | | Must be unambiguous and timezone-aware; otherwise use no estimate |
| Framed IPv4 / IPv6 | framed_ip_address | | N/A | Optional |

RADIUS accounting remains the authoritative source for billing and session lifecycle. Device inventory is an operational reconciliation view only.

### OLT profile

| Source field | Normalized contract field | Source semantics | Unit / enum mapping | Missing-field behavior |
|---|---|---|---|---|
| ONU/ONT key | onu_id | | | |
| OLT identity | device_id | | | |
| PON interface key | pon_port_id | | | |
| Vendor serial | vendor_serial | Metadata only | | Optional; never tenant key |
| ONU state | operational_state | | | Unknown if unmapped |
| PON state | operational_state | | | Unknown if unmapped |
| Optical RX | OpticalMetric | Direction and measurement point | dBm or verified source unit | Omit, never invent |
| Optical TX | OpticalMetric | Direction and measurement point | dBm or verified source unit | Omit, never invent |
| Alarm source code | source_code | Preserve exact vendor code | | Required |
| Alarm severity | severity | Document mapping | | Indeterminate if unmapped |
| Measurement / alarm time | observed_at | Source timestamp semantics | UTC conversion evidence | Reject ambiguous timestamps |

Never compare or convert optical readings unless the source unit, measurement direction, measurement point and scale are verified. Preserve the raw vendor alarm code alongside any normalized severity.

## 7. Tenant-safe identity association

- Device record is bound to exactly one tenant by server-side configuration: Yes / No
- ONU-to-subscriber association source:
- Binding key (must be tenant-scoped and device-scoped):
- Duplicate mapping behavior:
- Unknown / disabled mapping behavior:
- Cross-tenant isolation test fixture:
- Serial/MAC values are never used as tenant selectors or authorization inputs: Confirmed / Not confirmed

A vendor serial or MAC may be useful metadata, but it is not globally unique authorization proof. Subscriber association must use a server-owned tenant-scoped binding with explicit uniqueness and lifecycle rules.

## 8. Sanitized fixtures and test evidence

For each operation, retain a sanitized fixture and its SHA-256 outside any secret-bearing configuration. Fixtures must be traceable to the exact hardware/software profile.

| Scenario | Captured? | Fixture / hash | Test result |
|---|---|---|---|
| Normal populated response | | | |
| Empty response | | | |
| Partial response / missing optional fields | | | |
| Unknown enum / alarm severity | | | |
| Duplicate identifiers | | | |
| Malformed XML / SNMP value / CLI output | | | |
| Oversized response | | | |
| Permission denied | | | |
| Timeout / connection loss | | | |
| Stale data | | | |
| Pagination boundary / cursor replay | | | |
| Tenant mismatch / ambiguous subscriber binding | | | |

All fixtures must be scrubbed of subscriber names, phone numbers, PPP credentials, IPs that identify production networks, serials that identify customers, community strings, keys, tokens and private configuration. Preserve only synthetic or deliberately anonymized identifiers required to test parsing.

## 9. Read-only security acceptance

- Dedicated read-only account created: Yes / No
- Read operations tested successfully: Yes / No
- Configuration write denied by device: Yes / No
- Service-affecting action denied by device: Yes / No
- SNMP SET denied (if SNMP): Yes / No
- Arbitrary RPC / CLI unavailable in adapter API: Yes / No
- SSH host-key / TLS certificate verification tested: Yes / No
- Credentials retrieved server-side and redacted from logs: Yes / No
- Tenant isolation and fail-closed mapping tests passed: Yes / No
- Response / record / time / concurrency bounds tested: Yes / No

Attach sanitized evidence references. Do not attach passwords, keys, full running configurations or raw customer data.

## 10. Compatibility decision

| Gate | Result | Evidence reference |
|---|---|---|
| Exact model/board/software identity captured | Pass / Fail | |
| Official matching YANG/MIB/command package reviewed | Pass / Fail / N/A | |
| Required data path/OID/command confirmed | Pass / Fail | |
| Live read-only query validated | Pass / Fail | |
| Device-side write denial proven | Pass / Fail | |
| Fixtures and parser tests complete | Pass / Fail | |
| Tenant-safe identity mapping proven | Pass / Fail | |
| Load/polling impact measured | Pass / Fail | |
| Physical lab interoperability passed | Pass / Fail | |

**Final status:** Not assessed / Development only / Lab validated / Approved for named release

**Supported exact identity (model + board + software release):**

**Known limitations:**

**Approval owner and date:**

A driver must not advertise support for an entire Huawei family based on one tested model or release. Compatibility claims must name the exact validated model/board/software profile and be backed by evidence.
