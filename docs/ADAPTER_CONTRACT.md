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
