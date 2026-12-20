# Payment Reconciliation Worker v1

## Purpose

The reconciliation worker processes durable payment-gateway jobs only through explicitly registered, server-owned provider adapters. It does not load adapter modules from tenant data, database values, or arbitrary environment-selected import paths.

## Provider isolation

- The worker registry is an immutable mapping of provider identifiers to trusted adapter callables supplied by server-side composition code.
- The registry's exact keys are passed to PostgreSQL when claiming jobs.
- The claim query filters with `provider = ANY(...)` inside the same `FOR UPDATE SKIP LOCKED` transaction. Jobs for providers absent from the registry are not leased.
- Dispatch selects the adapter by the job's exact provider. There is no fallback adapter and no cross-provider routing.
- A registry mismatch is treated as a review-required internal safety error, not as a payment confirmation.
- Both job leasing and expired-lease recovery are filtered to the exact immutable registry keys. An SSLCommerz-only worker cannot lease or recover Stripe/bKash jobs.
- An empty registry performs no queue recovery or leasing. The CLI refuses to start unless SSLCommerz is explicitly enabled.

## Payment safety

A provider adapter must query the authoritative provider API and validate the exact tenant, payment intent, merchant account, server-owned order reference, amount, currency, and provider transaction identity. A confirmed result must pass a canonical `VerifiedGatewayEvent` through the existing verified-event processor before the adapter returns `confirmed`.

The worker records queue outcomes only. It never creates payment records or journal entries. Provider timeouts and unknown states retry with bounded backoff. Failed, ambiguous, unsupported, or risk-held evidence must not be represented as paid.

## Current provider registration status

- SSLCommerz transaction-query adapter: implemented in PR #120, but not yet activated in the worker entry point.
- Stripe and bKash: no reconciliation adapter is registered by this milestone.
- No provider live mode is enabled by this worker change.
- Official provider sandbox certification remains a separate external release gate.

## Validation requirements

CI must verify provider-filtered SQL claims, empty-registry no-op behavior, exact adapter dispatch, rejection of invalid registry keys, no cross-provider fallback, lease fencing, PostgreSQL migration/integration behavior, Ruff, FreeRADIUS integration, and Ubuntu 24.04 package compatibility.
