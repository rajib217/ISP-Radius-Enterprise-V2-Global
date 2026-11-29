# Prometheus and Grafana monitoring

## Operator security notification worker

The worker exposes Prometheus metrics at `/metrics` on `127.0.0.1:9108` by default. The endpoint has no authentication, so keep it on loopback or a trusted private monitoring network. Do not publish it to the internet.

1. Run a Prometheus agent on the worker host, or set `OPERATOR_NOTIFICATION_METRICS_HOST` to a private interface and firewall the port to the Prometheus server.
2. Merge `notification-worker-prometheus.yml` into the Prometheus server configuration. Its `rule_files` path assumes you copy `notification-worker-alerts.yml` to `/etc/prometheus/rules/`.
3. Validate the configuration with `promtool check config /etc/prometheus/prometheus.yml` and `promtool check rules /etc/prometheus/rules/notification-worker-alerts.yml`, then reload Prometheus.
4. In Grafana, import `grafana/notification-worker-dashboard.json` and select the Prometheus datasource when prompted.
5. Configure Grafana contact points and notification policies separately. The rule file defines Prometheus alert conditions; it does not configure email, Telegram, Slack or other alert delivery.

Alerts cover scrape/worker/database availability, pending backlog, dead-letter items, repeated retries, SMTP errors and lack of recent successful delivery while pending work exists.

### Important limitations

- Queue depth and queue age are sampled on each worker cycle. Age metrics use the outbox row's `created_at` timestamp, so they measure end-to-end time since enqueue, including any scheduled retry delay. P50/P95 are calculated over pending rows in PostgreSQL. The oldest-processing metric helps identify stuck leases.
- The last-success metric is process-local and resets when the worker restarts. The no-recent-success alert intentionally treats a zero timestamp plus pending work as unhealthy.
- Metrics are aggregate and intentionally avoid tenant IDs, recipient addresses, notification IDs and event payloads.
- A working dashboard does not prove SMTP delivery. Configure provider credentials and verify delivery with a controlled test notification before production use.
- Prometheus must scrape the worker's actual metrics address. If Prometheus is remote, do not leave the worker bound to loopback and assume it will be reachable.
