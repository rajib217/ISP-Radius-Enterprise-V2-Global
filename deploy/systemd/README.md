# Linux systemd deployment

## Private REST API

The API unit listens on `127.0.0.1:8000` and is intended to sit behind a
TLS-terminating reverse proxy. It runs as the unprivileged `isp-radius` user,
loads a root-owned environment file and restarts on failure.

Install the API environment and service after the release and virtual
environment exist:

```sh
sudo install -d -o root -g isp-radius -m 0750 /etc/isp-radius
sudo install -o root -g isp-radius -m 0640 deploy/systemd/api.env.example /etc/isp-radius/api.env
sudoedit /etc/isp-radius/api.env
sudo chmod 0640 /etc/isp-radius/api.env
sudo install -m 0644 deploy/systemd/isp-radius-api.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now isp-radius-api
sudo systemctl status isp-radius-api
```

Replace all example values. Set the exact operator and subscriber portal
origins, use the runtime-only PostgreSQL role, and keep MFA enforcement enabled.
The reverse proxy should forward only the required headers and be the only
network path to the loopback API listener. The service trusts forwarded headers
only from `127.0.0.1`; do not expose port 8000 directly.

Verify liveness and database-backed readiness locally:

```sh
curl --fail http://127.0.0.1:8000/health/live
curl --fail http://127.0.0.1:8000/health/ready
sudo journalctl -u isp-radius-api -f
```

Liveness confirms the process responds. Readiness additionally confirms that
the API can acquire a database connection and execute `SELECT 1`. Neither
endpoint proves operator provisioning, RADIUS authentication or NAS
interoperability. Keep the health endpoints behind localhost or the trusted
reverse proxy and do not publish metrics or internal diagnostics publicly.

## Dynamic authorization worker

This is the baseline deployment for the RADIUS dynamic-authorization worker.
Apply PostgreSQL migrations through `0011_dynamic_authorization_worker_leases.sql`
before starting the service.

## Install

The checked-in service unit expects the release at
`/opt/isp-radius/current` and its virtual environment at
`/opt/isp-radius/venv`. Adjust the unit if your release layout differs.

```sh
sudo useradd --system --home /opt/isp-radius --shell /usr/sbin/nologin isp-radius
sudo install -d -o root -g isp-radius -m 0750 /etc/isp-radius
sudo install -o root -g isp-radius -m 0640 deploy/systemd/worker.env.example /etc/isp-radius/worker.env
sudoedit /etc/isp-radius/worker.env
sudo chmod 0640 /etc/isp-radius/worker.env
sudo install -m 0644 deploy/systemd/isp-radius-command-worker.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now isp-radius-command-worker
```

Keep the environment file readable only by root and the service group. Replace
all example credentials. Prefer a secrets manager for DATABASE_URL and NAS
shared secrets. The worker supports secret references such as
`env:RADIUS_NAS_EDGE_01`; the actual secret must be injected at runtime and
must never be committed.

## Verify and operate

```sh
sudo systemctl status isp-radius-command-worker
sudo journalctl -u isp-radius-command-worker -f
curl --fail http://127.0.0.1:9811/health/live
curl --fail http://127.0.0.1:9811/health/ready
curl --fail http://127.0.0.1:9811/metrics
```

Readiness becomes healthy after the first successful worker cycle. Liveness
only confirms the HTTP listener responds. It does not prove that a NAS is
reachable. systemd restarts unexpected process exits. On SIGTERM, the worker
stops between dispatch cycles; an interrupted in-flight lease is recovered
after expiry.

## Prometheus monitoring

Merge `deploy/monitoring/prometheus-worker.yml` into a local Prometheus agent
configuration and load `deploy/monitoring/worker-alerts.yml` as rule files.
The metrics listener binds to `127.0.0.1:9811` without authentication. Never
expose it directly to the public internet. The metrics endpoint reads queue
depth, oldest pending age, in-flight leases, and terminal failures/rejections
from PostgreSQL. Alert thresholds are starter values and must be tuned to
traffic and operational SLOs.

## Production logs

The worker emits structured JSON to stdout/stderr. systemd stores these records
in journald:

```sh
journalctl -u isp-radius-command-worker --since "1 hour ago"
journalctl -u isp-radius-command-worker -p warning
```

Configure persistent journald storage and retention to suit disk capacity and
audit policy. Keep `LOG_LEVEL=INFO` in production. Never log subscriber
passwords, RADIUS shared secrets, database credentials, or full packet payloads.

## Production controls

Use a dedicated least-privilege PostgreSQL role and TLS for remote database
connections. Restrict outbound UDP to approved NAS CoA/Disconnect endpoints
and restrict inbound health access to localhost. Back up PostgreSQL and test
restores. The worker is at-least-once: if a NAS processes a packet but the
worker crashes before recording its ACK, a retry may send a duplicate. Validate
each NAS model and firmware in a lab before production rollout.


## Scheduled accounting report delivery worker

The accounting report worker is a separate process from the security notification worker. It leases due tenant schedules, creates durable report delivery records, generates the previous completed local calendar period and sends XLSX attachments using SMTP STARTTLS. The delivery queue is separate from the security notification outbox.

Install and enable the unit after deploying the package and configuring SMTP credentials:

```sh
sudo install -m 0644 deploy/systemd/isp-radius-accounting-report-worker.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now isp-radius-accounting-report-worker
sudo systemctl status isp-radius-accounting-report-worker
sudo journalctl -u isp-radius-accounting-report-worker -f
curl --fail http://127.0.0.1:9110/metrics
```

Set `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, and optional paired `SMTP_USERNAME`/`SMTP_PASSWORD` in the root-owned worker environment file. The worker always requires STARTTLS and validates the SMTP certificate. Restrict the metrics listener to localhost or a trusted monitoring network. SMTP delivery is at-least-once, not exactly-once.


## Subscriber contact verification delivery worker

The contact verification worker delivers one-time codes for the tenant-scoped subscriber contact verification API. It uses the shared SMTP settings for email and an optional fixed HTTPS JSON SMS endpoint for phone delivery. It must use the same `SUBSCRIBER_CONTACT_KMS_KEY_ID` and `SUBSCRIBER_CONTACT_VERIFICATION_PEPPER` as every API instance.

Install and enable the service:

```sh
sudo install -m 0644 deploy/systemd/isp-radius-contact-verification-worker.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now isp-radius-contact-verification-worker
sudo systemctl status isp-radius-contact-verification-worker
sudo journalctl -u isp-radius-contact-verification-worker -f
```

Generate a strong verification pepper with `openssl rand -hex 32`. Keep the same value in the API and worker secret configuration. Configure `SUBSCRIBER_CONTACT_KMS_KEY_ID` with least-privilege KMS GenerateDataKey/Decrypt permissions. If SMS delivery is enabled, set `SUBSCRIBER_CONTACT_SMS_URL` to a fixed HTTPS endpoint and `SUBSCRIBER_CONTACT_SMS_TOKEN` to its bearer token.

The SMS adapter sends JSON with `to`, `message` and `reference` fields using HTTP POST and bearer authentication. Redirects are not followed. The provider must accept this contract; adapt the sender for providers with a different API. If SMS is not configured, phone challenges remain queued and phone contacts cannot be verified. Email delivery can operate independently.

The worker stores no plaintext code in PostgreSQL or logs. Challenge codes are encrypted with the subscriber contact KMS context and decrypted only in process memory for delivery. Delivery is at-least-once, not exactly-once. A worker crash after provider acceptance but before queue acknowledgement can cause a duplicate message containing the same short-lived code.
