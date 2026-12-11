"""Dual-control refund request reservation and decision workflow."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import psycopg

from isp_radius.billing.refunds import _REFUND_CHANNELS, _aware, _money, _refund_accounts


def _request_digest(payload: dict[str, object]) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def create_refund_approval_request(
    connection: psycopg.Connection, *, tenant_id: str, payment_id: str,
    requester_user_id: str, idempotency_key: str, amount: Decimal,
    refund_channel: str, external_reference: str, reason: str,
    refunded_at: datetime, expires_in: timedelta = timedelta(hours=4),
) -> dict[str, object]:
    tenant_id, payment_id, requester_user_id = (
        str(UUID(tenant_id)), str(UUID(payment_id)), str(UUID(requester_user_id))
    )
    amount = _money(amount)
    refunded_at = _aware(refunded_at, "refunded_at")
    now = datetime.now(UTC)
    if refunded_at > now + timedelta(minutes=5):
        raise ValueError("refunded_at cannot be in the future")
    if refund_channel not in _REFUND_CHANNELS:
        raise ValueError("unsupported refund channel")
    if not isinstance(external_reference, str) or not 1 <= len(external_reference.strip()) <= 160:
        raise ValueError("external refund reference is required")
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
        raise ValueError("refund reason must contain 3 to 500 characters")
    if not isinstance(idempotency_key, str) or not 8 <= len(idempotency_key.strip()) <= 128:
        raise ValueError("idempotency_key must contain 8 to 128 nonblank characters")
    if not timedelta(minutes=5) <= expires_in <= timedelta(hours=24):
        raise ValueError("approval expiry must be between 5 minutes and 24 hours")
    external_reference, reason, idempotency_key = (
        external_reference.strip(), reason.strip(), idempotency_key.strip()
    )
    connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                       (f"refund-approval:{tenant_id}:{idempotency_key}",))
    existing = connection.execute(
        """SELECT id, request_digest FROM payment_refund_approval_requests
            WHERE tenant_id = %s AND idempotency_key = %s""",
        (tenant_id, idempotency_key),
    ).fetchone()
    payment = connection.execute(
        """SELECT amount, currency, channel, confirmed_at FROM payments
            WHERE tenant_id = %s AND id = %s FOR UPDATE""",
        (tenant_id, payment_id),
    ).fetchone()
    if payment is None:
        raise LookupError("payment not found in the active tenant")
    payment_amount, currency, payment_channel, confirmed_at = payment
    if refunded_at < confirmed_at:
        raise ValueError("refunded_at cannot precede payment confirmation")
    if refund_channel != payment_channel:
        raise ValueError("refund channel must match the original payment channel")
    payload = {
        "tenant_id": tenant_id, "payment_id": payment_id,
        "requester_user_id": requester_user_id, "amount": str(amount),
        "currency": currency, "refund_channel": refund_channel,
        "external_reference": external_reference, "reason": reason,
        "refunded_at": refunded_at.isoformat(),
    }
    digest = _request_digest(payload)
    if existing is not None:
        if existing[1] != digest:
            raise ValueError("idempotency_key was already used for a different refund request")
        return get_refund_approval_request(
            connection, tenant_id=tenant_id, request_id=str(existing[0])
        )
    if connection.execute(
        "SELECT 1 FROM payment_refunds WHERE tenant_id=%s AND external_reference=%s",
        (tenant_id, external_reference),
    ).fetchone() is not None:
        raise ValueError("external refund reference was already recorded")

    balances = connection.execute(
        """SELECT
             COALESCE((SELECT SUM(a.amount) FROM payment_allocations a
               WHERE a.tenant_id=%s AND a.payment_id=%s),0)
             - COALESCE((SELECT SUM(r.amount) FROM payment_allocation_reversals r
               JOIN payment_allocations a ON a.tenant_id=r.tenant_id AND a.id=r.allocation_id
               WHERE a.tenant_id=%s AND a.payment_id=%s),0),
             COALESCE((SELECT SUM(amount) FROM payment_refunds
               WHERE tenant_id=%s AND payment_id=%s),0),
             COALESCE((SELECT SUM(amount) FROM payment_refund_approval_requests
               WHERE tenant_id=%s AND payment_id=%s AND status IN ('pending','approved')
               AND expires_at > now()),0)""",
        (tenant_id,payment_id,tenant_id,payment_id,tenant_id,payment_id,tenant_id,payment_id),
    ).fetchone()
    if amount > payment_amount - balances[0] - balances[1] - balances[2]:
        raise ValueError("refund request exceeds available unallocated customer credit")
    _refund_accounts(connection, tenant_id=tenant_id, payment_id=payment_id)
    request_id = str(uuid4())
    connection.execute(
        """INSERT INTO payment_refund_approval_requests (
             id,tenant_id,payment_id,requester_user_id,amount,currency,refund_channel,
             external_reference,reason,refunded_at,idempotency_key,request_digest,
             requested_at,expires_at)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (request_id,tenant_id,payment_id,requester_user_id,amount,currency,refund_channel,
         external_reference,reason,refunded_at,idempotency_key,digest,now,now+expires_in),
    )
    connection.execute(
        """INSERT INTO payment_refund_approval_events
           (id,tenant_id,request_id,actor_user_id,action)
           VALUES (%s,%s,%s,%s,'requested')""",
        (str(uuid4()),tenant_id,request_id,requester_user_id),
    )
    return get_refund_approval_request(connection, tenant_id=tenant_id, request_id=request_id)


def decide_refund_approval_request(
    connection: psycopg.Connection, *, tenant_id: str, request_id: str,
    approver_user_id: str, approve: bool, decision_reason: str,
) -> dict[str, object]:
    tenant_id, request_id, approver_user_id = (
        str(UUID(tenant_id)), str(UUID(request_id)), str(UUID(approver_user_id))
    )
    if not isinstance(decision_reason, str) or not 3 <= len(decision_reason.strip()) <= 500:
        raise ValueError("decision reason must contain 3 to 500 characters")
    request_payment = connection.execute(
        """SELECT payment_id FROM payment_refund_approval_requests
            WHERE tenant_id=%s AND id=%s""",
        (tenant_id,request_id),
    ).fetchone()
    if request_payment is None:
        raise LookupError("refund approval request not found")
    payment_id = request_payment[0]
    connection.execute(
        "SELECT 1 FROM payments WHERE tenant_id=%s AND id=%s FOR UPDATE",
        (tenant_id,payment_id),
    )
    row = connection.execute(
        """SELECT requester_user_id, amount, expires_at, status
             FROM payment_refund_approval_requests
            WHERE tenant_id=%s AND id=%s FOR UPDATE""",
        (tenant_id,request_id),
    ).fetchone()
    requester, amount, expires_at, status = row
    requester = str(requester)
    if requester == approver_user_id:
        raise ValueError("the requester cannot approve or reject their own refund")
    if status != "pending":
        raise ValueError("refund approval request is no longer pending")
    if expires_at <= datetime.now(UTC):
        connection.execute(
            """UPDATE payment_refund_approval_requests SET status='expired'
                 WHERE tenant_id=%s AND id=%s""", (tenant_id,request_id)
        )
        connection.execute(
            """INSERT INTO payment_refund_approval_events
               (id,tenant_id,request_id,actor_user_id,action,reason)
               VALUES (%s,%s,%s,%s,'expired','Approval window elapsed')""",
            (str(uuid4()),tenant_id,request_id,approver_user_id),
        )
        return get_refund_approval_request(
            connection, tenant_id=tenant_id, request_id=request_id
        )
    if approve:
        balances = connection.execute(
            """SELECT
                 COALESCE((SELECT SUM(a.amount) FROM payment_allocations a
                   WHERE a.tenant_id=%s AND a.payment_id=%s),0)
                 - COALESCE((SELECT SUM(r.amount) FROM payment_allocation_reversals r
                   JOIN payment_allocations a ON a.tenant_id=r.tenant_id AND a.id=r.allocation_id
                   WHERE a.tenant_id=%s AND a.payment_id=%s),0),
                 COALESCE((SELECT SUM(amount) FROM payment_refunds
                   WHERE tenant_id=%s AND payment_id=%s),0)""",
            (tenant_id,payment_id,tenant_id,payment_id,tenant_id,payment_id),
        ).fetchone()
        reserved = connection.execute(
            """SELECT COALESCE(SUM(amount),0) FROM payment_refund_approval_requests
                WHERE tenant_id=%s AND payment_id=%s AND status IN ('pending','approved')
                  AND expires_at>now() AND id<>%s""",
            (tenant_id,payment_id,request_id),
        ).fetchone()[0]
        payment_amount = connection.execute(
            "SELECT amount FROM payments WHERE tenant_id=%s AND id=%s",
            (tenant_id,payment_id),
        ).fetchone()[0]
        if amount > payment_amount - balances[0] - balances[1] - reserved:
            raise ValueError("refund request no longer fits available customer credit")
    next_status = "approved" if approve else "rejected"
    connection.execute(
        """UPDATE payment_refund_approval_requests
              SET status=%s, approver_user_id=%s, decided_at=now(), decision_reason=%s
            WHERE tenant_id=%s AND id=%s""",
        (next_status,approver_user_id,decision_reason.strip(),tenant_id,request_id),
    )
    connection.execute(
        """INSERT INTO payment_refund_approval_events
           (id,tenant_id,request_id,actor_user_id,action,reason)
           VALUES (%s,%s,%s,%s,%s,%s)""",
        (str(uuid4()),tenant_id,request_id,approver_user_id,next_status,decision_reason.strip()),
    )
    return get_refund_approval_request(connection,tenant_id=tenant_id,request_id=request_id)


def get_refund_approval_request(
    connection: psycopg.Connection, *, tenant_id: str, request_id: str
) -> dict[str, object]:
    row = connection.execute(
        """SELECT id,payment_id,requester_user_id,amount,currency,refund_channel,
                  external_reference,reason,refunded_at,status,requested_at,expires_at,
                  approver_user_id,decided_at,decision_reason,recorded_at
             FROM payment_refund_approval_requests WHERE tenant_id=%s AND id=%s""",
        (str(UUID(tenant_id)),str(UUID(request_id))),
    ).fetchone()
    if row is None:
        raise LookupError("refund approval request not found")
    keys=("id","payment_id","requester_user_id","amount","currency","refund_channel",
          "external_reference","reason","refunded_at","status","requested_at","expires_at",
          "approver_user_id","decided_at","decision_reason","recorded_at")
    return dict(zip(keys,row,strict=True))


def list_refund_approval_requests(
    connection: psycopg.Connection, *, tenant_id: str,
    status: str | None = None, limit: int = 50, offset: int = 0,
) -> dict[str, object]:
    tenant_id = str(UUID(tenant_id))
    allowed = {"pending", "approved", "rejected", "expired", "recorded"}
    if status is not None and status not in allowed:
        raise ValueError("unsupported refund approval status")
    if not 1 <= limit <= 100 or not 0 <= offset <= 1_000_000:
        raise ValueError("refund approval pagination is outside the supported range")
    where = "tenant_id=%s" + (" AND status=%s" if status else "")
    params = (tenant_id, status) if status else (tenant_id,)
    total = connection.execute(
        f"SELECT COUNT(*) FROM payment_refund_approval_requests WHERE {where}", params
    ).fetchone()[0]
    rows = connection.execute(
        f"""SELECT id,payment_id,requester_user_id,amount,currency,refund_channel,
                   external_reference,reason,refunded_at,status,requested_at,expires_at,
                   approver_user_id,decided_at,decision_reason,recorded_at
              FROM payment_refund_approval_requests WHERE {where}
             ORDER BY requested_at DESC,id DESC LIMIT %s OFFSET %s""",
        (*params, limit, offset),
    ).fetchall()
    keys = ("id","payment_id","requester_user_id","amount","currency","refund_channel",
            "external_reference","reason","refunded_at","status","requested_at","expires_at",
            "approver_user_id","decided_at","decision_reason","recorded_at")
    return {"total": total, "items": [dict(zip(keys,row,strict=True)) for row in rows]}


def get_refund_approval_events(
    connection: psycopg.Connection, *, tenant_id: str, request_id: str,
) -> list[dict[str, object]]:
    tenant_id, request_id = str(UUID(tenant_id)), str(UUID(request_id))
    if connection.execute(
        "SELECT 1 FROM payment_refund_approval_requests WHERE tenant_id=%s AND id=%s",
        (tenant_id,request_id),
    ).fetchone() is None:
        raise LookupError("refund approval request not found")
    rows = connection.execute(
        """SELECT actor_user_id,action,reason,occurred_at
             FROM payment_refund_approval_events
            WHERE tenant_id=%s AND request_id=%s ORDER BY occurred_at,id""",
        (tenant_id,request_id),
    ).fetchall()
    return [
        {"actor_user_id":row[0],"action":row[1],"reason":row[2],"occurred_at":row[3]}
        for row in rows
    ]
