# Huawei BNG and OLT Adapter Architecture

**Status:** Architecture proposal only. No Huawei device command, RPC, YANG path, MIB object, or firmware compatibility is approved until verified against the exact product and software release.

## 1. Goals and boundaries

Provide vendor-neutral, tenant-safe, read-only visibility for Huawei access networks without coupling the core platform to one Huawei product family.

Treat the two device roles separately:

- **BNG / BRAS:** active subscriber-session inventory and device health. The adapter may reconcile a live BNG view with RADIUS accounting, but RADIUS accounting remains the billing/session-lifecycle source of truth.
- **OLT:** ONU/ONT, PON-port, optical telemetry, board/port health and alarm inventory. An OLT is not a BNG session source and must not be forced into the existing `SessionInventoryAdapter` contract.

Initial scope is read-only. No subscriber activation/deactivation, service-profile changes, VLAN changes, ONU authorization, optical power changes, firmware upgrades, configuration writes, reboot, or arbitrary CLI/RPC execution.

## 2. Product and release profiles

"Huawei BNG" and "Huawei OLT" are not sufficiently precise device identities for a production driver. Before implementation, record for each lab target:

- Product family and exact model (for example, the specific NetEngine/ME-series BNG or MA-series OLT).
- Chassis, control/forwarding board and line-card types where relevant.
- VRP/software release and patch/build identifier.
- Enabled management plane and transport (NETCONF/SSH, SNMPv3, or a documented vendor management API).
- Supported YANG module names/revisions and advertised NETCONF capabilities.
- Supported MIB modules/revisions and exact object support.
- Read-only account role, permitted RPCs/commands, and SNMPv3 VACM view.
- Sanitized sample response fixtures captured from that exact release.

Do not infer support from another Huawei family, another board, a generic VRP version, or an online example. Generate a compatibility profile only after a real capability/fixture check.

## 3. Management transport selection

Use a per-model transport profile, not a universal Huawei command implementation.

### 3.1 NETCONF/YANG

Prefer NETCONF over SSH when the target model/release officially exposes the required operational data and the feature is enabled.

- Discover and record server capabilities and supported YANG module revisions during controlled onboarding.
- Use only reviewed, fixed read-only RPCs and data paths derived from the exact vendor YANG package.
- Restrict queries to operational state; do not expose arbitrary XML/RPC input to callers.
- Validate namespace, list keys, pagination behavior, response size and optional fields with release-specific fixtures.
- Enforce SSH host-key verification and a dedicated least-privilege device account.
- Do not assume Juniper's `get-subscribers` RPC exists on Huawei.

Huawei's documentation describes proprietary `huawei` YANG models, IETF models and OpenConfig models; the supported model set is product-specific and must be obtained for the exact product/software version.

### 3.2 Fixed read-only CLI profile

Some BNG releases or operational datasets may not expose a suitable NETCONF/YANG read interface. In that case, a separately reviewed CLI profile may be considered only when:

- The exact command is confirmed in the official command reference for the target release.
- The command is strictly observational and does not enter a configuration context.
- The command is constant in code. User input must never become a command, argument fragment or shell string.
- Output parsing is bounded and tested against captured fixtures for each supported release.
- The device role denies configuration commands independently of application controls.

Do not build a generic SSH terminal or arbitrary command runner.

### 3.3 SNMPv3 for OLT inventory and telemetry

Use SNMPv3 authPriv with a dedicated read-only user and a narrowly scoped VACM view for the exact MIB objects needed.

Potential OLT read domains, subject to model-specific MIB verification:

- Chassis, shelf, board and port inventory/health.
- PON interface state and counters.
- ONU/ONT identity and operational state.
- Optical receive/transmit telemetry where exposed.
- Alarm and event inventory.

SNMP traps/informs may feed an alarm-ingestion path, but traps are notifications, not proof of current state. Reconcile important alarms with a read query. Do not use SNMP SET. Do not use SNMPv1/v2c or write communities for production integrations.

### 3.4 Management systems and northbound APIs

If the operator uses a Huawei NMS/EMS such as an iMaster family product, evaluate its documented northbound API as a separate integration profile. Do not assume the NMS API is present or licensed. Keep credentials and tenant authorization server-side.

## 4. Adapter and domain boundaries

### 4.1 BNG subscriber adapter

Implement against the existing read-only `SessionInventoryAdapter` contract when the exact BNG operational data can be safely mapped.

Expected normalized fields, only when supplied by the verified source:

- Opaque NAS/device identity, tenant context and session identifier.
- Tenant-resolved opaque subscriber identifier.
- Access/session type and state.
- Framed IPv4/IPv6 address and access interface.
- Observation timestamp and source freshness.
- Optional session start time only when the device provides an unambiguous timezone-aware value.

Identity mapping must be server-owned and tenant-scoped. A username from a device response is a lookup input only; it is never an authority or tenant selector. Unknown, ambiguous, disabled or cross-tenant mappings fail closed. Never return raw credentials or use device inventory as a substitute for accounting records.

### 4.2 OLT device-inventory adapter

Define a separate contract before implementing OLT drivers. Candidate capabilities:

- `device.health.read`
- `onu.inventory.read`
- `pon.port.read`
- `optical.metrics.read`
- `alarm.list`

The contract should use opaque identifiers and bounded pages. It must not pretend an ONU/ONT is a RADIUS session. Model ONU/ONT association to a subscriber only through a tenant-scoped server-side binding, preferably using a composite device/slot/port/PON/ONT identity and verified serial number. MAC address or serial alone must not be globally trusted as a tenant key.

Potential normalized OLT records:

- OLT device, frame/slot/board, PON port and ONU/ONT identifiers.
- Vendor serial number and optional equipment identifier.
- Operational/admin state as distinct fields.
- Optical metrics with units, measurement time and source.
- Alarm code/severity/time with vendor source identifiers.
- Explicit freshness and partial-data indicators.

Do not invent missing optical values, treat stale values as current, or convert vendor alarm severities without a documented mapping.

### 4.3 Shared transport components

Reusable transport primitives may provide connection pooling, verified SSH/TLS, SNMPv3 authPriv, deadlines, bounded response decoding, retry classification, secret redaction and metrics. Keep product-specific RPCs, YANG paths, MIB OIDs and parsers in versioned model profiles. A shared transport must not imply shared device semantics.

## 5. Security and operational controls

- Bind each configured device to exactly one server-owned tenant and NAS/device record.
- Enforce tenant and device authorization before any network call.
- Require SSH host-key verification for NETCONF/SSH and certificate verification for HTTPS APIs.
- Require SNMPv3 authPriv and read-only VACM views for SNMP.
- Keep device credentials in the server-side secret store; never return or log them.
- Fixed allowlists only. No arbitrary RPC, XML, CLI, OID walk scope, SNMP SET or configuration operation exposed to API callers.
- Apply per-device concurrency limits, request deadlines, response-size and record-count ceilings, bounded pagination and short-lived opaque cursors.
- Sanitize vendor error messages and raw payloads before logs or API responses.
- Treat timeouts, malformed responses, unknown schema revisions, stale snapshots and ambiguous identity mappings as explicit errors or partial data, never as successful empty inventory.
- Inventory polling must not overload BNG control planes or OLT management processors. Poll intervals and concurrency require lab/load evidence.

## 6. Validation and acceptance gates

For every supported model/release profile:

1. Capture product/model, board, VRP release, NETCONF capabilities, YANG revisions and MIB revisions.
2. Verify official command/RPC/object documentation for that exact release.
3. Create least-privilege read-only accounts and prove denied write/configuration operations at the device.
4. Capture sanitized fixtures for populated, empty, partial, malformed, oversized, timeout and permission-denied responses.
5. Test namespace/version drift, pagination, duplicate identities, IPv4/IPv6, missing fields, stale data and unit conversions.
6. Test tenant isolation, duplicate/unknown mappings, disabled devices and cross-tenant spoofing.
7. Run load tests with realistic subscriber/ONU counts and bounded polling.
8. Validate against physical lab hardware. Mock tests alone do not establish device compatibility.
9. Record exact model/release/board/firmware, test date, fixture provenance and known limitations in the compatibility matrix.

## 7. Delivery sequence

1. Inventory available Huawei BNG and OLT models and software versions in the target ISP environment.
2. Obtain the matching official command references, YANG packages and MIB packages.
3. Finalize the OLT device-inventory contract separately from the session contract.
4. Implement one read-only BNG profile and one read-only OLT profile for explicitly selected lab models.
5. Add sanitized fixtures, mock transports, parser tests, security tests and CI.
6. Complete live lab interoperability and least-privilege verification before advertising support.
7. Add more models only as separately validated profiles.

## 8. Official Huawei reference material

- [Huawei: What Is YANG?](https://info.support.huawei.com/info-finder/encyclopedia/en/YANG.html) — explains Huawei proprietary, IETF and OpenConfig YANG model families and directs operators to product/version-specific model packages.
- [Huawei: What Is NETCONF?](https://info.support.huawei.com/info-finder/encyclopedia/en/detail?action=queryEntityDetail&keyword=NETCONF) — describes NETCONF RPC framing, capabilities and the distinction between read and configuration operations.
- [Huawei Info-Finder MIB Query](https://info.support.huawei.com/info-finder/) — use the exact product model to identify supported MIB modules; a generic MIB list is not proof that a particular object is supported.
- [Huawei SNMP MIB-view troubleshooting](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_ce/en/content/ce/05_edesk_dc_snmp_cannot_get_infromation_from_NMS/edesk_dc_snmp_cannot_get_infromation_from_NMS_edesk002.html) — documents MIB-view access restrictions; configure a narrowly scoped read-only view for the integration.

These references explain management mechanisms. They do not establish that a particular BNG/OLT model exposes a particular subscriber, ONU, optical or alarm dataset.
