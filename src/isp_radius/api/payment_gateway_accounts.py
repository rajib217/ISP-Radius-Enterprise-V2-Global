"""Operator API for tenant-scoped payment gateway account and risk-review lifecycle."""
from __future__ import annotations

import json
from decimal import Decimal
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request

from isp_radius.billing.gateways import VerifiedGatewayEvent
from isp_radius.billing.payments import process_verified_gateway_event
from isp_radius.persistence.operator_repository import (
    enqueue_operator_security_notification,
    operator_session_recently_mfa_verified,
)
from isp_radius.persistence.payment_gateway_credentials_repository import (
    create_or_rotate_payment_gateway_credentials,
    disable_payment_gateway_account,
    get_next_payment_gateway_credential_version,
    list_payment_gateway_accounts,
)
from isp_radius.security.operator_auth import OperatorPrincipal
from isp_radius.security.payment_gateway_credentials import encrypt_gateway_credentials


def _reject_duplicate_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def _payload(body: bytes) -> dict[str, object]:
    if len(body) > 20_000:
        raise HTTPException(status_code=413, detail="Payment gateway request is too large")
    try:
        value = json.loads(body, object_pairs_hook=_reject_duplicate_pairs)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid payment gateway request") from None
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail="Invalid payment gateway request")
    return value


def _risk_review_item(row) -> dict[str, object]:
    return {
        "id": str(row[0]),
        "provider": row[1],
        "account_key": row[2],
        "payment_intent_id": str(row[3]),
        "order_reference": row[4],
        "validation_id": row[5],
        "transaction_id": row[6],
        "amount": str(row[7]),
        "currency": row[8],
        "provider_occurred_at": row[9].isoformat(),
        "risk_level": int(row[10]),
        "status": row[11],
        "received_at": row[12].isoformat(),
        "review_requested_by": str(row[13]) if row[13] else None,
        "review_requested_at": row[14].isoformat() if row[14] else None,
        "reviewed_by": str(row[15]) if row[15] else None,
        "reviewed_at": row[16].isoformat() if row[16] else None,
        "review_reason": row[17],
    }


_RISK_REVIEW_SELECT = """
    SELECT id, provider, gateway_account_key, payment_intent_id,
           provider_order_reference, provider_validation_id,
           external_transaction_id, amount::text, currency,
           provider_occurred_at, risk_level, status, received_at,
           review_requested_by, review_requested_at, reviewed_by,
           reviewed_at, review_reason
      FROM payment_gateway_risk_reviews
"""


def _require_recent_mfa(connection, principal: OperatorPrincipal) -> None:
    if not operator_session_recently_mfa_verified(
        connection, session_id=principal.session_id, max_age_seconds=600,
    ):
        raise HTTPException(status_code=403, detail="Recent MFA verification is required")


def _audit_risk_review(
    connection,
    *,
    principal: OperatorPrincipal,
    request: Request,
    action: str,
    review_id: str,
    metadata: dict[str, object] | None = None,
) -> None:
    connection.execute(
        """
        INSERT INTO operator_audit_events (
            id, tenant_id, actor_user_id, actor_kind, action,
            correlation_id, target_type, target_id, remote_ip, metadata
        ) VALUES (%s, %s, %s, 'operator', %s, %s,
                  'payment_gateway_risk_review', %s, %s, %s::jsonb)
        """,
        (
            str(uuid4()), principal.tenant_id, principal.user_id, action,
            request.headers.get("X-Request-ID", "")[:128] or None,
            review_id, request.client.host if request.client else None,
            json.dumps(metadata or {}),
        ),
    )


def _enqueue_risk_review_notifications(
    connection, *, tenant_id: str, review_id: str, event_type: str,
    recipient_ids: list[str],
) -> None:
    """Write deduplicated, non-secret review alerts in the state-change transaction."""
    for recipient_id in sorted(set(recipient_ids)):
        enqueue_operator_security_notification(
            connection,
            notification_id=str(uuid4()),
            tenant_id=tenant_id,
            recipient_user_id=recipient_id,
            event_type=event_type,
            dedupe_key=f"gateway-risk-review:{review_id}:{event_type}:{recipient_id}",
            payload={"risk_review_id": review_id},
        )


def create_payment_gateway_account_router(
    *,
    database_dependency,
    require_permission,
    csrf_guard,
    origin_guard,
    key_provider_factory=None,
) -> APIRouter:
    """Create tenant-bound gateway account and risk-review operator routes."""
    router = APIRouter()
    database_injection = Depends(database_dependency)
    manage_injection = Depends(require_permission("billing:gateway:manage"))
    review_injection = Depends(require_permission("billing:gateway:risk_review"))

    def key_provider():
        if key_provider_factory is not None:
            return key_provider_factory()
        from isp_radius.security.aws_kms import payment_gateway_credential_key_provider

        return payment_gateway_credential_key_provider()

    @router.post("/operator/payment-gateway-accounts")
    async def create_or_rotate_account(
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = manage_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        payload = _payload(await request.body())
        provider = payload.get("provider")
        account_key = payload.get("account_key")
        credentials = payload.get("credentials")
        if set(payload) != {"provider", "account_key", "credentials"}:
            raise HTTPException(status_code=400, detail="Invalid payment credential request")
        if not isinstance(provider, str) or not isinstance(account_key, str):
            raise HTTPException(status_code=400, detail="Provider and account key are required")
        try:
            with connection.transaction():
                credential_version = get_next_payment_gateway_credential_version(
                    connection,
                    tenant_id=principal.tenant_id,
                    provider=provider,
                    account_key=account_key,
                )
            encrypted = encrypt_gateway_credentials(
                credentials,
                tenant_id=principal.tenant_id,
                provider=provider,
                account_key=account_key,
                credential_version=credential_version,
                key_provider=key_provider(),
            )
            with connection.transaction():
                account = create_or_rotate_payment_gateway_credentials(
                    connection,
                    tenant_id=principal.tenant_id,
                    actor_user_id=principal.user_id,
                    provider=provider,
                    account_key=account_key,
                    credential_version=credential_version,
                    encrypted=encrypted,
                )
                audit_action = (
                    "billing.payment_gateway.credentials_configured"
                    if credential_version == 1
                    else "billing.payment_gateway.credentials_rotated"
                )
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        correlation_id, metadata
                    ) VALUES (%s, %s, %s, 'operator', %s, %s, %s::jsonb)
                    """,
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        audit_action,
                        request.headers.get("X-Request-ID", "")[:128] or None,
                        json.dumps({
                            "provider": account["provider"],
                            "account_key": account["account_key"],
                            "credential_version": account["credential_version"],
                        }),
                    ),
                )
        except ValueError as exc:
            status_code = 409 if "version changed during rotation" in str(exc) else 400
            raise HTTPException(status_code=status_code, detail=str(exc)) from None
        except Exception as exc:  # noqa: BLE001 - sanitize KMS and database errors.
            if isinstance(exc, psycopg.IntegrityError):
                raise HTTPException(
                    status_code=409,
                    detail="Payment gateway account key is already assigned or unavailable",
                ) from None
            raise HTTPException(
                status_code=503,
                detail="Payment credential encryption service unavailable",
            ) from None
        return {
            "provider": account["provider"],
            "account_key": account["account_key"],
            "credential_version": account["credential_version"],
            "status": account["status"],
        }

    @router.get("/operator/payment-gateway-accounts")
    def read_accounts(
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = manage_injection,
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ):
        return {
            "items": list_payment_gateway_accounts(
                connection, tenant_id=principal.tenant_id, limit=limit, offset=offset,
            ),
            "limit": limit,
            "offset": offset,
        }

    @router.delete("/operator/payment-gateway-accounts/{provider}/{account_key}")
    async def disable_account(
        provider: str,
        account_key: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = manage_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        with connection.transaction():
            disabled = disable_payment_gateway_account(
                connection,
                tenant_id=principal.tenant_id,
                actor_user_id=principal.user_id,
                provider=provider,
                account_key=account_key,
            )
            if disabled:
                connection.execute(
                    """
                    INSERT INTO operator_audit_events (
                        id, tenant_id, actor_user_id, actor_kind, action,
                        correlation_id, metadata
                    ) VALUES (%s, %s, %s, 'operator',
                              'billing.payment_gateway.account_disabled',
                              %s, %s::jsonb)
                    """,
                    (
                        str(uuid4()), principal.tenant_id, principal.user_id,
                        request.headers.get("X-Request-ID", "")[:128] or None,
                        json.dumps({"provider": provider, "account_key": account_key}),
                    ),
                )
        if not disabled:
            raise HTTPException(status_code=404, detail="Payment gateway account not found")
        return {"provider": provider, "account_key": account_key, "status": "disabled"}

    @router.get("/operator/payment-gateway-risk-reviews")
    def list_risk_reviews(
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = review_injection,
        review_status: str | None = Query(default=None, alias="status"),
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ):
        allowed = {"pending", "approval_pending", "cleared", "rejected"}
        if review_status is not None and review_status not in allowed:
            raise HTTPException(status_code=422, detail="Unsupported risk-review status")
        query = _RISK_REVIEW_SELECT + " WHERE tenant_id = %s"
        params: list[object] = [principal.tenant_id]
        if review_status is not None:
            query += " AND status = %s"
            params.append(review_status)
        query += " ORDER BY received_at DESC, id DESC LIMIT %s OFFSET %s"
        params.extend((limit, offset))
        rows = connection.execute(query, params).fetchall()
        return {
            "items": [_risk_review_item(row) for row in rows],
            "limit": limit,
            "offset": offset,
        }

    @router.get("/operator/payment-gateway-risk-reviews/{review_id}")
    def get_risk_review(
        review_id: str,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = review_injection,
    ):
        try:
            normalized_id = str(UUID(review_id))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid risk-review identifier") from None
        row = connection.execute(
            _RISK_REVIEW_SELECT + " WHERE tenant_id = %s AND id = %s",
            (principal.tenant_id, normalized_id),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Risk review not found")
        return _risk_review_item(row)

    @router.post("/operator/payment-gateway-risk-reviews/{review_id}/request")
    async def request_risk_review(
        review_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = review_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        _require_recent_mfa(connection, principal)
        try:
            normalized_id = str(UUID(review_id))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid risk-review identifier") from None
        with connection.transaction():
            row = connection.execute(
                """
                UPDATE payment_gateway_risk_reviews
                   SET status = 'approval_pending',
                       review_requested_by = %s,
                       review_requested_at = now()
                 WHERE tenant_id = %s AND id = %s AND status = 'pending'
                RETURNING id
                """,
                (principal.user_id, principal.tenant_id, normalized_id),
            ).fetchone()
            if row is None:
                exists = connection.execute(
                    "SELECT 1 FROM payment_gateway_risk_reviews WHERE tenant_id = %s AND id = %s",
                    (principal.tenant_id, normalized_id),
                ).fetchone()
                if exists is None:
                    raise HTTPException(status_code=404, detail="Risk review not found")
                raise HTTPException(status_code=409, detail="Risk review is not pending")
            _audit_risk_review(
                connection, principal=principal, request=request,
                action="billing.payment_gateway.risk_review.requested",
                review_id=normalized_id,
            )
            reviewers = connection.execute(
                """
                SELECT membership.user_id
                  FROM operator_tenant_memberships AS membership
                  JOIN operator_users AS operator
                    ON operator.id = membership.user_id
                 WHERE membership.tenant_id = %s
                   AND membership.status = 'active'
                   AND membership.role IN ('owner', 'admin', 'billing')
                   AND operator.status = 'active'
                   AND membership.user_id <> %s
                 ORDER BY membership.user_id
                """,
                (principal.tenant_id, principal.user_id),
            ).fetchall()
            _enqueue_risk_review_notifications(
                connection,
                tenant_id=principal.tenant_id,
                review_id=normalized_id,
                event_type="billing.risk_review.requested",
                recipient_ids=[str(item[0]) for item in reviewers],
            )
        return {"id": normalized_id, "status": "approval_pending"}

    @router.post("/operator/payment-gateway-risk-reviews/{review_id}/decision")
    async def decide_risk_review(
        review_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = review_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        _require_recent_mfa(connection, principal)
        try:
            normalized_id = str(UUID(review_id))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid risk-review identifier") from None
        payload = _payload(await request.body())
        decision = payload.get("decision")
        reason = payload.get("reason")
        if (
            set(payload) != {"decision", "reason"}
            or not isinstance(decision, str)
            or decision not in {"cleared", "rejected"}
        ):
            raise HTTPException(status_code=400, detail="Invalid risk-review decision")
        if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 500:
            raise HTTPException(
                status_code=422,
                detail="A review reason of 1 to 500 characters is required",
            )
        reason = reason.strip()
        with connection.transaction():
            current = connection.execute(
                """
                SELECT status, review_requested_by
                  FROM payment_gateway_risk_reviews
                 WHERE tenant_id = %s AND id = %s
                 FOR UPDATE
                """,
                (principal.tenant_id, normalized_id),
            ).fetchone()
            if current is None:
                raise HTTPException(status_code=404, detail="Risk review not found")
            if current[0] != "approval_pending":
                raise HTTPException(
                    status_code=409, detail="Risk review is not awaiting a decision",
                )
            if str(current[1]) == principal.user_id:
                raise HTTPException(
                    status_code=409, detail="A different operator must decide this review",
                )
            row = connection.execute(
                """
                UPDATE payment_gateway_risk_reviews
                   SET status = %s, reviewed_by = %s,
                       reviewed_at = now(), review_reason = %s
                 WHERE tenant_id = %s AND id = %s AND status = 'approval_pending'
                RETURNING id
                """,
                (decision, principal.user_id, reason, principal.tenant_id, normalized_id),
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=409, detail="Risk review is not awaiting a decision")
            _audit_risk_review(
                connection, principal=principal, request=request,
                action=f"billing.payment_gateway.risk_review.{decision}",
                review_id=normalized_id,
                metadata={"reason": reason},
            )
            requester = connection.execute(
                """
                SELECT review_requested_by
                  FROM payment_gateway_risk_reviews
                 WHERE tenant_id = %s AND id = %s
                """,
                (principal.tenant_id, normalized_id),
            ).fetchone()
            if requester is not None and requester[0] is not None:
                _enqueue_risk_review_notifications(
                    connection,
                    tenant_id=principal.tenant_id,
                    review_id=normalized_id,
                    event_type=f"billing.risk_review.{decision}",
                    recipient_ids=[str(requester[0])],
                )
        return {"id": normalized_id, "status": decision, "ledger_posted": False}


    @router.post("/operator/payment-gateway-risk-reviews/{review_id}/release")
    async def release_cleared_risk_review(
        review_id: str,
        request: Request,
        connection: psycopg.Connection = database_injection,
        principal: OperatorPrincipal = review_injection,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        """Release only the exact immutable evidence approved by a distinct operator."""
        origin_guard(request)
        csrf_guard(request, principal, csrf_token)
        _require_recent_mfa(connection, principal)
        try:
            normalized_id = str(UUID(review_id))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid risk-review identifier") from None

        with connection.transaction():
            review = connection.execute(
                """
                SELECT id, provider, gateway_account_key, payment_intent_id,
                       provider_order_reference, provider_validation_id,
                       external_transaction_id, amount::text, currency,
                       provider_occurred_at, payload_digest, status,
                       released_at, released_payment_id
                  FROM payment_gateway_risk_reviews
                 WHERE tenant_id = %s AND id = %s
                """,
                (principal.tenant_id, normalized_id),
            ).fetchone()
            if review is None:
                raise HTTPException(status_code=404, detail="Risk review not found")

            if review[12] is not None and review[13] is not None:
                payment_row = connection.execute(
                    """
                    SELECT id, payment_number
                      FROM payments
                     WHERE tenant_id = %s AND id = %s
                    """,
                    (principal.tenant_id, review[13]),
                ).fetchone()
                if payment_row is None:
                    raise HTTPException(
                        status_code=503, detail="Released payment record is unavailable",
                    )
                _audit_risk_review(
                    connection, principal=principal, request=request,
                    action="billing.payment_gateway.risk_review.release_replayed",
                    review_id=normalized_id,
                    metadata={"payment_id": str(payment_row[0])},
                )
                return {
                    "id": normalized_id,
                    "status": "released",
                    "payment_id": str(payment_row[0]),
                    "payment_number": payment_row[1],
                    "duplicate": True,
                }

            if review[11] != "cleared":
                raise HTTPException(
                    status_code=409, detail="Only a cleared risk review can be released",
                )

            event = VerifiedGatewayEvent(
                event_id=f"risk-review:{normalized_id}",
                order_reference=review[4],
                external_transaction_id=review[6],
                status="confirmed",
                amount=Decimal(review[7]),
                currency=review[8],
                occurred_at=review[9],
                payload_digest=review[10],
            )
            try:
                result = process_verified_gateway_event(
                    connection,
                    tenant_id=principal.tenant_id,
                    provider=review[1],
                    gateway_account_key=review[2],
                    event=event,
                    risk_review_id=normalized_id,
                )
            except (ValueError, TypeError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from None

            payment = result.get("payment")
            if result.get("outcome") == "confirmed" and isinstance(payment, dict):
                _audit_risk_review(
                    connection, principal=principal, request=request,
                    action="billing.payment_gateway.risk_review.released",
                    review_id=normalized_id,
                    metadata={"payment_id": str(payment["id"])},
                )
                response = {
                    "id": normalized_id,
                    "status": "released",
                    "payment_id": str(payment["id"]),
                    "payment_number": payment["payment_number"],
                    "duplicate": bool(result.get("duplicate")),
                }
            else:
                _audit_risk_review(
                    connection, principal=principal, request=request,
                    action="billing.payment_gateway.risk_review.release_rejected",
                    review_id=normalized_id,
                    metadata={"processor_outcome": str(result.get("outcome", "unknown"))},
                )
                response = None

        if response is None:
            raise HTTPException(
                status_code=409,
                detail="Payment release was rejected by the verified-payment processor",
            )
        return response

    return router
