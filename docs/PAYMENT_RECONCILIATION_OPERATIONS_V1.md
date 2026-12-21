# Payment Reconciliation Worker Operations v1

## Status and scope

The worker has an immutable server-owned provider registry with explicit SSLCommerz, Stripe and bKash adapters. Each provider is registered only when its own explicit environment flag is true. The process refuses to start unless at least one provider is explicitly enabled.

This is an implementation milestone, not provider certification. Use only authorized merchant sandbox accounts for staging verification. No production merchant certification, finance/security signoff, or live activation is claimed.

## Required deployment settings

Install the package with its KMS extra:

```bash
python -m pip install '.[aws-kms]'
```

Required environment:

- `DATABASE_URL`: PostgreSQL connection for the worker's restricted database role.
- `PAYMENT_GATEWAY_KMS_KEY_ID`: KMS key used by the existing payment-credential envelope encryption.
- `AWS_REGION` (or `AWS_DEFAULT_REGION`): region for the KMS client.
- `PAYMENT_RECONCILIATION_SSLCOMMERZ_ENABLED`, `PAYMENT_RECONCILIATION_STRIPE_ENABLED`, and `PAYMENT_RECONCILIATION_BKASH_ENABLED`: each defaults to `false`; set only the provider(s) intentionally enabled for this worker.
- `SSLCOMMERZ_LIVE_ENABLED=false`, `STRIPE_LIVE_ENABLED=false`, and `BKASH_LIVE_ENABLED=false`: keep live credential processing disabled. Sandbox registration and live settlement are separate controls.

Optional worker tuning:

- `PAYMENT_RECONCILIATION_BATCH_SIZE` (default 10, range 1–100)
- `PAYMENT_RECONCILIATION_POLL_INTERVAL` (default 2 seconds, range 0.1–60)
- `PAYMENT_RECONCILIATION_LEASE_SECONDS` (default 90, range 5–300)
- `PAYMENT_RECONCILIATION_MAX_ATTEMPTS` (default 8, range 1–100)
- `PAYMENT_RECONCILIATION_RETRY_BASE_SECONDS` (default 15)
- `PAYMENT_RECONCILIATION_RETRY_MAX_SECONDS` (default 1800)
- `PAYMENT_RECONCILIATION_METRICS_HOST` (default 127.0.0.1)
- `PAYMENT_RECONCILIATION_METRICS_PORT` (default 9120)

The process validates all provider enable flags as exactly `true` or `false`. It initializes the KMS provider at startup, so a missing KMS extra, key ID, region, or KMS permission fails before any job is leased.

## Start and stop

Apply migrations 0052–0055 before enabling reconciliation providers. Migration 0053 is the Stripe checkout schema; migrations 0054 and 0055 are the bKash checkout and encrypted token-cache schemas. Ensure active tenant-scoped merchant credentials are present for each enabled provider and the worker database role has only the database privileges required by the reconciliation repository, credential reads, risk-review insert, and canonical verified-event processor.

Start:

```bash
isp-radius-payment-reconciliation-worker
```

Stop with SIGTERM or SIGINT. The worker stops polling and closes its PostgreSQL pool. Do not run a second worker with a different provider registry against the same queue unless its provider filter is intentionally disjoint.

## systemd deployment

The repository includes a hardened service unit and a safe environment template:

- `deploy/systemd/isp-radius-payment-reconciliation-worker.service`
- `deploy/systemd/payment-reconciliation.env.example`

Install the unit and create a root-owned environment file readable by the service group:

```bash
sudo install -D -o root -g root -m 0644 \
  deploy/systemd/isp-radius-payment-reconciliation-worker.service \
  /etc/systemd/system/isp-radius-payment-reconciliation-worker.service
sudo install -D -o root -g isp-radius -m 0640 \
  deploy/systemd/payment-reconciliation.env.example \
  /etc/isp-radius/payment-reconciliation.env
sudoedit /etc/isp-radius/payment-reconciliation.env
sudo systemctl daemon-reload
```

Replace every placeholder. Keep the environment file owned by `root:isp-radius` with mode `0640`. It contains the database connection and KMS key identifier, not merchant API secrets. Merchant credentials remain encrypted in PostgreSQL. Keep all provider flags false until the relevant authorized sandbox account and provider configuration are ready. Live-mode flags must remain false unless the separate production release gate has been approved.

After the intended provider flag(s) are enabled for an approved sandbox/staging worker:

```bash
sudo systemctl enable --now isp-radius-payment-reconciliation-worker.service
sudo systemctl status isp-radius-payment-reconciliation-worker.service
sudo journalctl -u isp-radius-payment-reconciliation-worker.service -f
```

Do not enable the service with every provider flag false: the worker intentionally exits rather than polling an unconfigured queue. The unit runs as the restricted `isp-radius` account, has no writable application filesystem, restarts on failure, and exposes metrics on loopback by default.

## Provider isolation

The registry is constructed in code, not from tenant data or arbitrary import paths. PostgreSQL lease claims and expired-lease recovery are both filtered by the exact registered provider set. A provider-only worker cannot lease or recover another provider's jobs. Mixed-provider workers lease and recover only the exact keys present in their immutable server-owned registry. An empty registry performs no recovery or leasing.

A job is confirmed only when its provider adapter performs the authoritative provider query, validates the exact tenant/account/session/intent/transaction/amount/currency facts, then invokes the canonical `process_verified_gateway_event` processor. SSLCommerz uses Transaction Query plus Order Validation; Stripe queries Checkout Session, PaymentIntent and Charge; bKash queries the stored Tokenized Checkout payment ID using its encrypted shared token cache. The queue worker itself never posts payment or journal rows.

## Metrics and alerts

The metrics endpoint is bound to loopback by default at `http://127.0.0.1:9120/metrics`. Keep it private. If Prometheus runs on another host, expose it only through a private network or authenticated monitoring proxy; do not bind the unauthenticated endpoint to a public interface.

Key metrics:

- `isp_radius_payment_reconciliation_worker_up`
- `isp_radius_payment_reconciliation_database_up`
- `isp_radius_payment_reconciliation_queue_depth{state=...}`
- `isp_radius_payment_reconciliation_oldest_pending_age_seconds`
- `isp_radius_payment_reconciliation_worker_errors_total{reason=...}`
- `isp_radius_payment_reconciliation_jobs_total{outcome=...}`
- `isp_radius_payment_reconciliation_last_cycle_timestamp_seconds`

Alert on worker/database down, growing oldest pending age, repeated cycle/metrics errors, dead-letter growth, review-required growth, and provider-unavailable outcomes. Reconcile alert thresholds with the service's expected payment volume and provider SLA before production.

## Release gates

Before production:
1. Complete real SSLCommerz sandbox timeout/lost-IPN recovery scenarios with an authorized merchant account.
2. Verify exact provider-side transaction query and Order Validation evidence, including pending, missing, duplicate, failed, risk-level-1 and mismatched-amount/currency cases.
3. PostgreSQL integration tests cover duplicate enqueue, tenant intent binding, simultaneous `SKIP LOCKED` leases, provider-scoped expired-lease recovery and lease-generation fencing across SSLCommerz, Stripe and bKash queue jobs. The SSLCommerz adapter also has PostgreSQL-backed credential, risk-hold, canonical payment-posting and duplicate-event coverage. Stripe and bKash adapter execution now has PostgreSQL-backed coverage using controlled provider responses, encrypted credentials and durable checkout sessions. Official provider sandbox interoperability, lost-response recovery and redacted merchant evidence remain required. Official provider sandbox scenarios remain a separate required gate.
4. Produce redacted evidence and obtain finance, security and operations signoff.
5. Obtain explicit production approval. Only then may the live processing flag be considered; the repository default remains false.

Do not enable a provider until its own authoritative adapter and provider-filtered tests are reviewed, official sandbox evidence is captured, and finance/security/operations approval is recorded.
