"""PostgreSQL persistence for tenant-scoped payment reconciliation jobs."""
from __future__ import annotations

import re
from uuid import UUID, uuid4


def enqueue_payment_reconciliation(
    connection,
    *,
    tenant_id: str,
    intent_id: str,
    request_key: str,
    reason: str,
    max_attempts: int = 8,
) -> dict[str, object]:
    tenant, intent = str(UUID(tenant_id)), str(UUID(intent_id))
    if not isinstance(request_key, str) or not 1 <= len(request_key) <= 128:
        raise ValueError("reconciliation request key is invalid")
    if reason not in {
        "callback_pending", "checkout_unknown", "stale_intent",
        "operator_requested", "provider_report",
    }:
        raise ValueError("reconciliation reason is invalid")
    if not 1 <= max_attempts <= 100:
        raise ValueError("max_attempts must be between 1 and 100")

    row = connection.execute(
        """
        SELECT intent.provider, intent.gateway_account_key, intent.status,
               account.status
          FROM payment_intents intent
          JOIN payment_gateway_accounts account
            ON account.tenant_id = intent.tenant_id
           AND account.provider = intent.provider
           AND account.account_key = intent.gateway_account_key
         WHERE intent.tenant_id = %s AND intent.id = %s
         FOR UPDATE OF intent, account
        """,
        (tenant, intent),
    ).fetchone()
    if row is None:
        raise LookupError("payment intent not found")
    provider, account_key, intent_status, account_status = row
    if intent_status != "pending":
        raise ValueError("only pending payment intents can be reconciled")
    if account_status != "active":
        raise ValueError("payment gateway account is disabled")

    job_id = str(uuid4())
    result = connection.execute(
        """
        INSERT INTO payment_gateway_reconciliation_jobs (
            id, tenant_id, payment_intent_id, provider, gateway_account_key,
            request_key, reason, max_attempts
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (tenant_id, request_key) DO UPDATE
            SET request_key = EXCLUDED.request_key
        RETURNING id, status, attempts, created_at, payment_intent_id
        """,
        (job_id, tenant, intent, provider, account_key, request_key, reason, max_attempts),
    ).fetchone()
    if result is None:
        raise RuntimeError("reconciliation enqueue returned no job")
    if str(result[4]) != intent:
        raise ValueError("idempotency key is already bound to a different payment intent")
    return {
        "id": str(result[0]), "status": result[1],
        "attempts": int(result[2]), "created_at": result[3],
    }


def _validated_provider_filter(providers: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    if any(
        not isinstance(provider, str)
        or not re.fullmatch(r"[a-z][a-z0-9_]{1,63}", provider)
        for provider in providers
    ):
        raise ValueError("provider filters must be safe lowercase identifiers")
    return tuple(sorted(set(providers)))


def lease_payment_reconciliation_jobs(
    connection, *, worker_id: str, providers: tuple[str, ...] | list[str],
    limit: int = 10, lease_seconds: int = 60,
) -> list[dict[str, object]]:
    owner = str(UUID(worker_id))
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    if not 5 <= lease_seconds <= 300:
        raise ValueError("lease_seconds must be between 5 and 300")
    if not providers:
        return []
    selected_providers = _validated_provider_filter(providers)
    rows = connection.execute(
        """
        WITH candidates AS (
            SELECT tenant_id, id
              FROM payment_gateway_reconciliation_jobs
             WHERE status IN ('queued', 'retry_wait')
               AND provider = ANY(%s)
               AND available_at <= now()
             ORDER BY available_at, created_at
             FOR UPDATE SKIP LOCKED
             LIMIT %s
        )
        UPDATE payment_gateway_reconciliation_jobs job
           SET status = 'leased', lease_owner = %s, lease_token = gen_random_uuid(),
               lease_generation = job.lease_generation + 1,
               lease_expires_at = now() + (%s * interval '1 second'),
               lease_started_at = now(),
               attempts = job.attempts + 1
          FROM candidates
         WHERE job.tenant_id = candidates.tenant_id AND job.id = candidates.id
        RETURNING job.id, job.tenant_id, job.payment_intent_id, job.provider,
                  job.gateway_account_key, job.reason, job.attempts,
                  job.lease_token, job.lease_generation, job.lease_expires_at, job.lease_started_at
        """,
        (list(selected_providers), limit, owner, lease_seconds),
    ).fetchall()
    return [
        {
            "id": str(row[0]), "tenant_id": str(row[1]),
            "intent_id": str(row[2]), "provider": row[3],
            "account_key": row[4], "reason": row[5],
            "attempts": int(row[6]), "lease_token": str(row[7]),
            "lease_generation": int(row[8]), "lease_expires_at": row[9], "lease_started_at": row[10],
        }
        for row in rows
    ]


def finish_payment_reconciliation_job(
    connection,
    *,
    job: dict[str, object],
    outcome: str,
    error_code: str | None = None,
    provider_status: str | None = None,
    retry_after_seconds: int = 30,
    correlation_id: str | None = None,
) -> bool:
    allowed = {
        "confirmed", "pending", "failed", "cancelled", "unknown",
        "review_required", "provider_unavailable", "unsupported",
    }
    if outcome not in allowed:
        raise ValueError("reconciliation outcome is invalid")
    if error_code is not None and not re.fullmatch(r"[a-z0-9_]{1,64}", error_code):
        raise ValueError("error code must be a safe lowercase identifier")
    if provider_status is not None and not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", provider_status):
        raise ValueError("provider status must be a safe identifier")
    if correlation_id is not None and not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", correlation_id):
        raise ValueError("correlation ID must be a safe identifier")
    if not 1 <= retry_after_seconds <= 86400:
        raise ValueError("retry delay must be between 1 and 86400 seconds")

    tenant, job_id = str(UUID(str(job["tenant_id"]))), str(UUID(str(job["id"])))
    token = str(UUID(str(job["lease_token"])))
    generation = int(job["lease_generation"])
    row = connection.execute(
        """
        SELECT attempts, max_attempts, lease_started_at
          FROM payment_gateway_reconciliation_jobs
         WHERE tenant_id = %s AND id = %s AND status = 'leased'
           AND lease_token = %s AND lease_generation = %s
           AND lease_expires_at > now()
         FOR UPDATE
        """,
        (tenant, job_id, token, generation),
    ).fetchone()
    if row is None:
        return False
    attempts, max_attempts, started_at = int(row[0]), int(row[1]), row[2]

    if outcome == "confirmed":
        status, available, completed, retry_code = "completed", None, True, None
    elif outcome in {"failed", "cancelled", "review_required", "unsupported"}:
        status, available, completed, retry_code = "review_required", None, True, error_code
    elif attempts >= max_attempts:
        status, available, completed, retry_code = "dead_letter", None, True, error_code or outcome
    else:
        status, available, completed, retry_code = "retry_wait", retry_after_seconds, False, error_code

    updated = connection.execute(
        """
        UPDATE payment_gateway_reconciliation_jobs
           SET status = %s,
               available_at = CASE WHEN %s IS NULL THEN available_at
                                   ELSE now() + (%s * interval '1 second') END,
               lease_owner = NULL, lease_token = NULL, lease_expires_at = NULL,
               lease_started_at = NULL,
               last_outcome = %s, last_error_code = %s,
               completed_at = CASE WHEN %s THEN now() ELSE NULL END
         WHERE tenant_id = %s AND id = %s AND status = 'leased'
           AND lease_token = %s AND lease_generation = %s
        """,
        (
            status, available, available, outcome, retry_code, completed,
            tenant, job_id, token, generation,
        ),
    )
    if updated.rowcount != 1:
        return False
    connection.execute(
        """
        INSERT INTO payment_gateway_reconciliation_attempts (
            id, tenant_id, job_id, attempt_number, lease_generation,
            outcome, provider_status, error_code, correlation_id,
            started_at, finished_at
        ) VALUES (
            %s, %s, %s, %s, %s, %s, %s, %s, %s,
            %s, now()
        )
        """,
        (
            str(uuid4()), tenant, job_id, attempts, generation, outcome,
            provider_status, retry_code, correlation_id, started_at,
        ),
    )
    return True


def recover_expired_payment_reconciliation_leases(
    connection, *, providers: tuple[str, ...] | list[str], max_attempts: int = 8,
) -> int:
    if not 1 <= max_attempts <= 100:
        raise ValueError("max_attempts must be between 1 and 100")
    selected_providers = _validated_provider_filter(providers)
    if not selected_providers:
        return 0
    cursor = connection.execute(
        """
        UPDATE payment_gateway_reconciliation_jobs
           SET status = CASE WHEN attempts >= LEAST(max_attempts, %s)
                             THEN 'dead_letter' ELSE 'retry_wait' END,
               available_at = now() + interval '15 seconds',
               lease_owner = NULL, lease_token = NULL, lease_expires_at = NULL,
               lease_started_at = NULL,
               last_outcome = 'unknown', last_error_code = 'worker_lease_expired',
               completed_at = CASE WHEN attempts >= LEAST(max_attempts, %s)
                                   THEN now() ELSE NULL END
         WHERE status = 'leased' AND provider = ANY(%s)
           AND lease_expires_at <= now()
        """,
        (max_attempts, max_attempts, list(selected_providers)),
    )
    return cursor.rowcount
