# Vendor Adapter Contract

## Adapter families
- **BNG/NAS adapters:** NAS identity, health, session query, CoA/disconnect support, vendor-specific authorization attributes and optional operational telemetry.
- **OLT/access adapters:** chassis/slot/port inventory, PON topology, ONU discovery, optical metrics, ONU state and supported provisioning operations.
- **Transport adapters:** SNMP, SSH/CLI, NETCONF, REST or vendor SDK clients. Transport is not itself proof of device capability.

## Required metadata
Every adapter declares stable ID, vendor, product families, supported firmware ranges, adapter version, transport requirements, credential scope and capability list.

## Capability rules
Capabilities are explicit and independently testable. Examples: `session.list`, `session.disconnect`, `onu.discover`, `onu.optical.read`, `onu.provision`, `device.health.read`. Unsupported operations return a typed unsupported result. Never infer support from a vendor label.

## Safety
Read operations should be the default. Mutating operations require validated input, audit correlation, timeouts, bounded retries and an explicit impact classification. Destructive or service-affecting operations require a caller-side approval policy. Credentials are retrieved from a secret provider and must never be logged.

## Initial Python interface
The initial scaffold defines metadata and capabilities in `src/isp_radius/adapters/contracts.py`. Concrete drivers are not included yet. Each driver must include unit tests with mocked transports and integration evidence from a hardware or vendor simulator lab.


## Read-only contract v1

The first executable adapter contract intentionally covers health and bounded,
read-only session inventory. It does not implement vendor transports or device
mutations.

### Request context

Session inventory calls receive an `AdapterRequestContext` containing:
- server-derived `tenant_id`;
- request `correlation_id`;
- optional authenticated `actor_id`.

The context must not contain device passwords, API tokens, private keys or
subscriber credentials. A driver must use the tenant-scoped device/credential
provider supplied by its application integration; it must never accept a
credential or tenant selector from device response data.

### Session inventory

An adapter may implement `SessionInventoryAdapter` only when it explicitly
declares `Capability.SESSION_LIST`. The application calls
`require_session_inventory` before invoking the optional operation.

- `SessionQuery.page_size` is bounded to 1..500.
- Filters use opaque application NAS and subscriber IDs, not untrusted display
  names or raw RADIUS packet attributes.
- `SessionPage` includes an observation timestamp and an optional bounded
  pagination cursor.
- Session start and observation timestamps must be timezone-aware.
- Device addresses are parsed as IPv4/IPv6 values.
- Drivers must not return credentials, challenge/response material, device
  configuration secrets or unbounded vendor payloads.

### Typed failures

Drivers raise `AdapterError` with a stable `AdapterErrorCode` and an explicit
retryable flag. The exception message must be a short sanitized operational
message. Raw HTTP bodies, CLI output, credentials and device response dumps
must be retained only in protected diagnostic channels, never placed in the
exception message or ordinary application logs.

### Mutation boundary

This contract version does not authorize session disconnect, ONU provisioning,
configuration changes or other service-affecting operations. Existing RADIUS
CoA/Disconnect remains the controlled subscriber-session action path. A future
device mutation contract must separately define impact classification,
authorization, approval correlation, idempotency, audit, timeout and recovery
semantics before any driver implements it.


## MikroTik RouterOS PPP session inventory

The first concrete driver is `MikroTikRouterOSAdapter` in
`src/isp_radius/adapters/mikrotik_routeros.py`. It implements only
`device.health.read` and `session.list`.

### Verified RouterOS interface

- Uses RouterOS REST `GET /rest/ppp/active` with an explicit
  `.proplist` for `.id,name,service,address,uptime,session-id`.
- Requires HTTPS and normal CA/hostname verification. A custom CA bundle may
  be supplied for a private router certificate authority. Insecure TLS modes
  and plain HTTP are not supported.
- RouterOS REST replies encode values as strings. The driver validates and
  converts the session ID, IP address and uptime before creating domain objects.
- RouterOS PPP active inventory exposes elapsed uptime, not an authoritative
  session-start timestamp. The contract's `started_at` is therefore an
  observation-time minus uptime estimate, not billing-grade accounting evidence.
- RouterOS REST GET does not document offset/limit pagination. The adapter
  bounds the response to 4 MiB and 10,000 records by default, then provides
  short-lived, single-use in-memory snapshot cursors for application pages.
  Cursors expire after 60 seconds by default, are local to the adapter process,
  and are not resumable after process restart. Oversized snapshots fail closed.
- A tenant-scoped `subscriber_id_resolver` must map the RouterOS PPP username
  to exactly one opaque application subscriber ID. Unknown or ambiguous users
  fail closed; raw RouterOS usernames are never returned in session objects.

### RouterOS account and service baseline

Create a dedicated RouterOS group with only `read`, `api` and `rest-api`
policies, then a dedicated user in that group. Restrict the user's allowed
source address to the RADIUS platform's management address. Enable
`www-ssl`, install a trusted certificate, limit `www-ssl available-from`
to the management network, and set `rest-plain=no`. Do not use the built-in
`read`, `write` or `full` groups as they may grant unrelated policies.
Do not provide administrator credentials to this adapter.

### Explicit non-goals and validation status

The driver issues HTTP GET only. It has no code path for POST, PUT, PATCH,
DELETE, console execution, session removal, configuration writes or reboot.
It does not implement CoA/Disconnect; the existing controlled RADIUS
CoA/Disconnect workflow remains separate.

Mock-transport tests cover TLS verification requirements, HTTP method/path,
authentication handling, tenant binding, subscriber mapping, parsing,
bounded snapshots, cursor expiry/replay behavior, malformed responses,
timeouts and sanitized failures. A live RouterOS hardware/CHR interoperability
run has not yet been performed. RouterOS versions and model-specific behavior
must be recorded from a lab device before production compatibility is claimed.


## Juniper MX BNG subscriber inventory

The initial `JuniperJunosAdapter` implementation is in
`src/isp_radius/adapters/juniper_junos.py`. It requests the fixed Junos
`get-subscribers` detail RPC over NETCONF/SSH through the optional
`juniper-netconf` dependency (`ncclient`). SSH host-key verification is
mandatory and uses an explicitly configured known-hosts file.

The transport does not accept arbitrary RPC names or CLI commands. The adapter
declares only `device.health.read` and `session.list`; it has no configuration,
commit, subscriber-delete, service activation/deactivation, or reboot path.

A tenant-scoped resolver maps the device User Name to one opaque application
subscriber ID. Unknown/ambiguous mappings fail closed and raw Junos usernames
are not returned. XML responses and record counts are bounded; opaque,
single-use in-memory cursors provide application pagination.

Junos login-time output can contain ambiguous timezone abbreviations. Until a
structured timezone-aware timestamp is proven for a supported Junos release,
the adapter uses the observation timestamp for `started_at`. This value is
not billing-grade evidence; RADIUS accounting remains authoritative.

Mock transport tests do not prove actual Junos RPC or XML compatibility. The
exact response fixture, minimum NETCONF login-class privileges, MX model,
Junos release, PPP/PPPoE and DHCP behavior, and live lab interoperability must
be validated before a compatibility claim or production use. See
`docs/JUNIPER_MX_READONLY_ADAPTER_DESIGN.md`.


## OLT device inventory contract v1

OLT inventory is a separate device-domain contract. An ONU/ONT is not a
subscriber RADIUS session, and OLT inventory must not be implemented by
pretending it is a `SessionInventoryAdapter`.

The executable types and protocols are in
`src/isp_radius/adapters/contracts.py`:

- `DeviceInventoryAdapter` defines separate read methods for ONU inventory,
  PON-port inventory, optical metrics and alarms.
- Capabilities are independently declared as `onu.inventory.read`,
  `pon.port.read`, `optical.metrics.read` and `alarm.list`.
- `require_device_inventory` fails closed when no OLT inventory capability is
  declared or a declared capability has no matching method.
- `DeviceInventoryQuery` uses opaque application device/PON-port IDs and
  bounds page size to 1..500. Cursors are opaque and bounded.
- ONU records use opaque ONU/device/PON identifiers. A vendor serial number
  is optional metadata only, never a global tenant key or authorization input.
- ONU and PON-port operational states are distinct enums. Unknown states must
  remain unknown rather than being guessed.
- Optical values use finite `Decimal` values with an explicit source unit and
  timezone-aware observation timestamp. Drivers must not invent values or
  silently convert units.
- Alarm records preserve the vendor source code and normalized severity. A
  vendor-specific severity mapping must be documented and tested per model and
  firmware profile. Observation and clear timestamps must be timezone-aware.
- Every returned page is limited to 500 items and carries an observation time.
  Drivers must enforce tighter transport response/record ceilings as needed.

This contract deliberately contains no SNMP OIDs, YANG paths, CLI commands,
NETCONF RPC names, provisioning methods or device mutation operations. Those
belong in an exact model/board/firmware profile only after official package
review and lab fixture validation. Subscriber association, if required, is
resolved separately through a tenant-scoped server-owned binding. The raw
serial number or MAC address cannot select a tenant or authorize access.

Unit tests cover capability gating, method completeness, query/page bounds,
timezone-aware timestamps, distinct operational states, finite optical values,
explicit units and alarm timestamp ordering. These tests validate the domain
contract only; they do not claim Huawei hardware compatibility.
