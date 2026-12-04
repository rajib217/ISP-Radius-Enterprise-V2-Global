# Juniper MX BNG Read-Only Subscriber Adapter Design

## Scope

The first Juniper driver will expose only the existing adapter contract capabilities:

- `device.health.read`
- `session.list`

The initial product scope is active subscriber inventory on Juniper MX Series BNG devices. It is not a generic Junos management client and must not expose arbitrary RPC or CLI execution.

## Evidence-backed device interface

The primary operational command is Junos `show subscribers` / `show subscribers detail`. Juniper documents this command for active subscriber visibility, including username, IP address, interface, state, session ID and login time where available. Juniper's command reference documents the required privilege level as `view`.

The corresponding Junos XML API RPC is `get-subscribers`. Juniper documents that operational commands with XML API counterparts can be requested over NETCONF, and that the RPC mapping can be confirmed on the target Junos release with:

```text
show subscribers detail | display xml rpc
```

The exact response XML schema and supported fields must be captured from each supported MX/Junos lab combination before a firmware compatibility claim is made. The driver must reject unknown or malformed record shapes rather than guessing.

## Transport and security

- Use NETCONF over SSH, normally TCP/830, through the maintained `ncclient` library as an optional Juniper transport dependency.
- Require SSH host-key verification. A configured known-hosts file is mandatory; do not provide an insecure host-key bypass.
- Use a dedicated Junos login class and account restricted to the `view` privilege and the minimum operational command/RPC access needed for subscriber inventory.
- Do not request configuration databases, secrets, routing tables, shell access or arbitrary CLI commands.
- The transport exposes one fixed operation: request the `get-subscribers` operational RPC with detail output. It must not accept a caller-supplied RPC tag or command string.
- Do not issue configuration, commit, reboot, subscriber-delete, service activation/deactivation, or other mutating RPCs.
- Credentials are supplied by the server-side secret provider and never included in errors or logs.

The exact Junos login-class command allow-list syntax and NETCONF RPC authorization behavior must be validated against the target Junos release. The adapter must not claim least-privilege enforcement based on a role name alone.

## Tenant-safe identity mapping

- The device identity and tenant are selected from the server-owned NAS record, never from NETCONF response fields or request filters.
- The NETCONF subscriber username is only an input to a tenant-scoped resolver.
- The resolver must return exactly one opaque application subscriber ID for the configured tenant.
- Unknown, ambiguous, disabled, or cross-tenant mappings fail closed.
- Raw device usernames, interface names and routing-instance names are not application subscriber identifiers.
- A query NAS filter that does not match the configured NAS returns an empty page; a tenant mismatch is denied.

## Session mapping

Initial mapping, subject to captured XML fixtures:

| Junos field | Adapter field |
|---|---|
| Session ID / Radius Accounting ID | Device session ID |
| User Name | Tenant-scoped resolver input only |
| Resolved application subscriber ID | `subscriber_id` |
| Configured NAS identity | `nas_id` |
| Active subscriber result | `SessionState.ACTIVE` |
| IP Address / IPv6 Address | Parsed IPv4/IPv6 address when a single address is available |
| Login Time | `started_at` only when a timezone-aware timestamp is unambiguous |

Junos text examples include timezone abbreviations such as PDT. Abbreviations are not globally unique, so the driver must not guess a timezone. If the structured response does not provide an unambiguous offset, `started_at` is an observation-time estimate and must be explicitly documented as non-authoritative. It must never be used as billing-grade accounting evidence. The RADIUS accounting session projection remains the billing source of truth.

Dual-stack subscriber output may contain multiple IPv4/IPv6 addresses or prefixes and can represent related PPPoE/DHCPv6 subscriber sessions. The first adapter release maps only one validated address to the current contract. It must not silently discard or conflate multiple independent session IDs. A future contract version may add address collections and parent/underlying session relationships.

## Pagination and resource limits

Juniper's documented `show subscribers` command does not establish a stable offset/limit paging API in the references reviewed for this design. The initial driver should therefore:

- request one bounded operational snapshot;
- enforce response-byte and record-count ceilings;
- sort records deterministically by session ID before snapshotting;
- expose short-lived, opaque, single-use in-memory cursors, matching the existing adapter contract pattern;
- reject over-limit snapshots rather than returning a partial inventory;
- document that cursors are process-local and not resumable after restart.

If the target Junos release offers a supported structured paging mechanism, it can be evaluated separately with version-specific evidence.

## Validation gates

Before merging an implementation:

1. Add mock NETCONF transport tests for host-key verification configuration, fixed RPC selection, timeout, connection failure, malformed XML, response-size and record-count limits, duplicate session IDs, IP parsing, identity mapping and tenant isolation.
2. Capture sanitized `show subscribers detail | display xml` fixtures from at least one MX BNG and record model, Junos release, MPC/line-card context and subscriber access type.
3. Validate NETCONF RPC behavior and the minimum read-only login class on a disposable lab router or supported Juniper simulator.
4. Test PPP/PPPoE and DHCP subscriber variants separately. Do not claim support for a variant without a fixture and lab result.
5. Keep live-device interoperability explicitly pending until the lab evidence is reviewed.

## Known limitations

- No Juniper hardware or simulator is currently available in CI; mock tests cannot establish actual Junos RPC compatibility.
- Juniper subscriber session IDs and XML output fields may vary with Junos release, subscriber type and feature set.
- A Junos session login timestamp is not a substitute for authoritative RADIUS accounting Start/Stop records.
- The first release is inventory-only. CoA/Disconnect remains on the existing RADIUS command path; this adapter cannot terminate sessions.
- This design does not authorize arbitrary NETCONF RPCs or generic Junos configuration management.

## Official references

- Juniper `show subscribers` command reference: https://www.juniper.net/documentation/us/en/software/junos/cli-reference/topics/ref/command/show-subscribers.html
- Juniper NETCONF/Junos XML API overview: https://www.juniper.net/documentation/us/en/software/junos/netconf/topics/concept/netconf-xml-protocol-and-junos-api-overview.html
- Juniper operational information over NETCONF: https://www.juniper.net/documentation/us/en/software/junos/netconf/topics/task/netconf-requesting-operational-information.html
- Juniper subscriber RADIUS accounting: https://www.juniper.net/documentation/us/en/software/junos/subscriber-mgmt-sessions/topics/topic-map/radius-accounting-subscriber-access.html
- Juniper subscriber management introduction: https://www.juniper.net/documentation/us/en/software/junos/subscriber-mgmt-getting-started/topics/topic-map/subscriber-management-introduction.html
