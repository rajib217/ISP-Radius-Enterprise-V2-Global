"""Private REST endpoint consumed by FreeRADIUS rlm_rest."""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
from collections.abc import AsyncIterator, Generator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from urllib.parse import parse_qs
from uuid import UUID, uuid4

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from psycopg_pool import ConnectionPool, PoolTimeout
from starlette.concurrency import run_in_threadpool

from isp_radius.aaa.accounting import normalize_accounting
from isp_radius.aaa.authentication_dispatcher import (
    DEFAULT_AUTHENTICATION_DISPATCHER,
    AuthenticationMethod,
)
from isp_radius.aaa.authorization import authorize_subscriber
from isp_radius.aaa.protocol_capabilities import get_protocol_capabilities
from isp_radius.api.accounting_configuration import create_accounting_configuration_router
from isp_radius.api.accounting_report_schedules import create_accounting_report_schedule_router
from isp_radius.api.accounting_reports import create_accounting_reports_router
from isp_radius.api.allocations import create_allocation_router
from isp_radius.api.bkash import create_bkash_router
from isp_radius.api.credit_notes import create_credit_note_router
from isp_radius.api.debit_notes import create_debit_note_router
from isp_radius.api.fiscal_periods import create_fiscal_period_router
from isp_radius.api.invoices import create_invoice_router
from isp_radius.api.payment_gateway_accounts import create_payment_gateway_account_router
from isp_radius.api.payments import create_payment_router
from isp_radius.api.receipts import create_receipt_router
from isp_radius.api.reconciliation import create_reconciliation_router
from isp_radius.api.refunds import create_refund_router
from isp_radius.api.sslcommerz import create_sslcommerz_webhook_router
from isp_radius.api.stripe import create_stripe_router
from isp_radius.api.subscriber_contact_verification import (
    create_subscriber_contact_verification_router,
)
from isp_radius.api.subscriber_contacts import create_subscriber_contact_router
from isp_radius.api.subscriber_portal_auth import create_subscriber_portal_auth_router
from isp_radius.api.subscriber_portal_dependencies import (
    create_subscriber_portal_session_dependency,
)
from isp_radius.api.subscriber_portal_documents import (
    create_subscriber_portal_document_router,
)
from isp_radius.billing.gateways import payment_gateway_adapter_factories
from isp_radius.persistence.operator_repository import (
    accept_operator_totp_step,
    activate_operator_totp_factor,
    approve_operator_factor_reset,
    approve_operator_provisioning_invitation,
    clear_operator_login_failures,
    complete_operator_provisioning_session,
    consume_api_rate_limit,
    consume_operator_login_mfa_challenge,
    consume_operator_mfa_challenge,
    consume_operator_provisioning_invitation,
    consume_operator_provisioning_webauthn_challenge,
    consume_operator_recovery_code,
    count_available_operator_recovery_codes,
    create_operator_factor_reset_request,
    create_operator_login_mfa_challenge,
    create_operator_mfa_challenge,
    create_operator_provisioning_session,
    create_operator_provisioning_webauthn_challenge,
    create_operator_session,
    create_operator_totp_factor,
    create_operator_webauthn_credential,
    enqueue_operator_security_notification,
    find_active_operator_totp_factor,
    find_active_operator_webauthn_credential,
    find_operator_memberships,
    find_operator_password_hash,
    find_operator_provisioning_invitation_approval_required,
    find_operator_tenant_membership,
    find_pending_operator_login_mfa_challenge,
    find_pending_operator_mfa_challenge,
    find_pending_operator_provisioning_webauthn_challenge,
    find_pending_operator_totp_factor,
    get_operator_notification_dashboard,
    has_available_operator_recovery_codes,
    insert_operator_audit_event,
    issue_operator_provisioning_invitation,
    list_active_operator_webauthn_credential_ids,
    list_operator_mfa_reset_requests,
    list_operator_notification_dead_letters,
    list_operator_provisioning_approvals,
    operator_login_rate_limited,
    operator_session_recently_mfa_verified,
    record_operator_login_failure,
    record_operator_mfa_challenge_failure,
    record_operator_provisioning_webauthn_failure,
    record_operator_totp_enrollment_failure,
    replace_operator_recovery_codes,
    replay_operator_security_notification,
    resolve_operator_provisioning_session,
    resolve_operator_session,
    revoke_operator_mfa_challenges,
    revoke_operator_provisioning_invitation,
    revoke_operator_session,
    revoke_operator_sessions_for_user,
    update_operator_webauthn_credential_after_assertion,
)
from isp_radius.persistence.session_monitoring_repository import (
    get_subscriber_session_summary,
    list_subscriber_sessions,
)
from isp_radius.persistence.session_repository import record_accounting_event_with_usage
from isp_radius.persistence.subscriber_billing_history_repository import (
    list_subscriber_billing_history,
)
from isp_radius.persistence.subscriber_detail_repository import get_subscriber_detail
from isp_radius.persistence.subscriber_directory_repository import list_subscriber_directory
from isp_radius.security.operator_auth import (
    OperatorPrincipal,
    burn_operator_password_verification,
    csrf_matches,
    hash_token,
    issue_session_tokens,
    normalize_operator_email,
    permissions_for_role,
    verify_operator_password,
)
from isp_radius.security.operator_mfa import (
    EncryptedTOTPSecret,
    decrypt_totp_secret,
    encrypt_totp_secret,
    generate_recovery_codes,
    generate_totp_secret,
    hash_recovery_code,
    totp_provisioning_uri,
    verify_totp,
)
from isp_radius.security.operator_provisioning import (
    generate_provisioning_token,
    hash_provisioning_token,
)
from isp_radius.security.webauthn import (
    WebAuthnVerificationError,
    generate_authentication_options_json,
    generate_registration_options_json,
    generate_webauthn_challenge,
    hash_webauthn_challenge,
    verify_webauthn_authentication,
    verify_webauthn_registration,
)


def _pool_sizes() -> tuple[int, int]:
    """Read bounded pool sizes so environment mistakes cannot exhaust PostgreSQL."""
    try:
        minimum = int(os.environ.get("DB_POOL_MIN_SIZE", "1"))
        maximum = int(os.environ.get("DB_POOL_MAX_SIZE", "10"))
    except ValueError as exc:
        raise RuntimeError("DB_POOL_MIN_SIZE and DB_POOL_MAX_SIZE must be integers") from exc
    if not 1 <= minimum <= maximum <= 100:
        raise RuntimeError("database pool sizes must satisfy 1 <= min <= max <= 100")
    return minimum, maximum


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    database_url = os.environ.get("DATABASE_URL")
    application.state.db_pool = None
    if database_url:
        minimum, maximum = _pool_sizes()
        pool = ConnectionPool(
            conninfo=database_url, min_size=minimum, max_size=maximum,
            timeout=2, open=False, name="isp-radius-api",
        )
        pool.open(wait=True, timeout=5)
        application.state.db_pool = pool
    try:
        yield
    finally:
        if application.state.db_pool is not None:
            application.state.db_pool.close()
            application.state.db_pool = None


app = FastAPI(
    title="ISP RADIUS Authentication API",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)


def _operator_rate_limit_policy(path: str, method: str) -> tuple[str, int, int]:
    """Return a bounded per-source policy for operator API traffic."""
    if path == "/operator/login":
        return "operator-login", 20, 300
    if path.endswith("/verify") and (
        path.startswith("/operator/login/")
        or "/provisioning/" in path
        or path in {"/operator/totp/enroll/verify", "/operator/webauthn/register/verify"}
    ):
        return "operator-mfa-verify", 10, 300
    if path == "/operator/mfa/provisioning/claim":
        return "operator-provisioning-claim", 8, 300
    if method in {"POST", "PUT", "PATCH", "DELETE"}:
        return "operator-write", 60, 60
    return "operator-read", 120, 60



def _subscriber_portal_rate_limit_policy(path: str, method: str) -> tuple[str, int, int]:
    """Keep public subscriber login limits independent from operator traffic."""
    if path in {
        "/subscriber-portal/login/challenge",
        "/subscriber-portal/login/verify",
    }:
        return "subscriber-portal-login", 10, 300
    if method in {"POST", "PUT", "PATCH", "DELETE"}:
        return "subscriber-portal-write", 30, 60
    return "subscriber-portal-read", 120, 60


def _rate_limit_source_ip(request: Request) -> str:
    """Use only the ASGI peer address, never client-supplied forwarding headers."""
    if request.client is None:
        return "unknown"
    try:
        return str(ip_address(request.client.host))
    except ValueError:
        return "unknown"


def _consume_api_rate_limit_from_pool(
    pool: ConnectionPool, *, key_hash: str, limit: int, window_seconds: int
) -> tuple[bool, int, int]:
    """Consume a shared rate-limit slot using a short independent DB transaction."""
    with pool.connection(timeout=2) as connection, connection.transaction():
        return consume_api_rate_limit(
            connection, key_hash=key_hash, limit=limit,
            window_seconds=window_seconds,
        )


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """Apply security headers and shared operator API rate limits."""
    rate_limit_headers: dict[str, str] = {}
    if (
        (
            request.url.path.startswith("/operator/")
            or request.url.path.startswith("/subscriber-portal/")
        )
        and request.method in {"GET", "POST", "PUT", "PATCH", "DELETE"}
        and os.environ.get("APP_ENV", "production").strip().lower() != "test"
    ):
        is_portal = request.url.path.startswith("/subscriber-portal/")
        bucket, limit, window_seconds = (
            _subscriber_portal_rate_limit_policy(request.url.path, request.method)
            if is_portal else _operator_rate_limit_policy(request.url.path, request.method)
        )
        namespace = "subscriber-portal-api" if is_portal else "operator-api"
        pool: ConnectionPool | None = getattr(request.app.state, "db_pool", None)
        if pool is None:
            response = JSONResponse(
                status_code=503, content={"detail": "Rate limit service unavailable"},
            )
        else:
            remote_ip = _rate_limit_source_ip(request)
            key_hash = hashlib.sha256(
                f"{namespace}:{bucket}:{remote_ip}".encode()
            ).hexdigest()
            try:
                allowed, remaining, retry_after = await run_in_threadpool(
                    _consume_api_rate_limit_from_pool,
                    pool,
                    key_hash=key_hash,
                    limit=limit,
                    window_seconds=window_seconds,
                )
            except (psycopg.Error, PoolTimeout, TimeoutError):
                response = JSONResponse(
                    status_code=503, content={"detail": "Rate limit service unavailable"},
                )
            else:
                rate_limit_headers = {
                    "X-RateLimit-Limit": str(limit),
                    "X-RateLimit-Remaining": str(remaining),
                    "X-RateLimit-Reset": str(retry_after),
                }
                if allowed:
                    response = await call_next(request)
                else:
                    response = JSONResponse(
                        status_code=429,
                        content={"detail": "Too many requests. Try again later."},
                    )
                    response.headers["Retry-After"] = str(retry_after)
    else:
        response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'none'; base-uri 'none'; form-action 'self'; "
        "frame-ancestors 'none'; object-src 'none'",
    )
    if request.url.scheme == "https":
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    if (
        request.url.path.startswith("/operator/")
        or request.url.path.startswith("/subscriber-portal/")
    ):
        response.headers.setdefault("Cache-Control", "no-store")
    for header, value in rate_limit_headers.items():
        response.headers[header] = value
    return response


def _database_connection(request: Request) -> Generator[psycopg.Connection, None, None]:
    pool: ConnectionPool | None = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Authentication backend unavailable")
    try:
        with pool.connection(timeout=2) as connection:
            yield connection
    except (psycopg.Error, PoolTimeout) as exc:
        raise HTTPException(
            status_code=503, detail="Authentication backend unavailable"
        ) from exc


_database_dependency = Depends(_database_connection)


def _monitoring_principal(authorization: str | None) -> str:
    """Resolve a read-only tenant principal from SHA-256 bearer-token hashes."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Monitoring authentication required")
    token = authorization[7:].strip()
    if not token or len(token) > 512:
        raise HTTPException(status_code=401, detail="Invalid monitoring credentials")
    try:
        entries = json.loads(os.environ.get("MONITORING_API_KEY_HASHES", ""))
    except (TypeError, json.JSONDecodeError):
        raise HTTPException(status_code=503, detail="Monitoring authentication is unavailable") from None
    if not isinstance(entries, dict) or not entries:
        raise HTTPException(status_code=503, detail="Monitoring authentication is unavailable")
    supplied_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    principal = None
    for key_hash, candidate in entries.items():
        if isinstance(key_hash, str) and hmac.compare_digest(supplied_hash, key_hash.lower()):
            principal = candidate
    if not isinstance(principal, dict):
        raise HTTPException(status_code=401, detail="Invalid monitoring credentials")
    permissions = principal.get("permissions")
    if not isinstance(permissions, list) or "sessions:read" not in permissions:
        raise HTTPException(status_code=403, detail="Monitoring permission denied")
    try:
        from uuid import UUID
        return str(UUID(principal.get("tenant_id")))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=503, detail="Monitoring principal is misconfigured") from None



def _monitoring_tenant_dependency(
    authorization: str | None = Header(default=None),
) -> str:
    """Authenticate monitoring requests before acquiring a database connection."""
    return _monitoring_principal(authorization)



def _operator_origin_guard(request: Request) -> None:
    allowed = {
        item.strip().rstrip("/")
        for item in os.environ.get("OPERATOR_ALLOWED_ORIGINS", "").split(",")
        if item.strip()
    }
    origin = request.headers.get("origin", "").rstrip("/")
    if not allowed:
        raise HTTPException(status_code=503, detail="Operator origin policy is not configured")
    if not origin or origin not in allowed:
        raise HTTPException(status_code=403, detail="Request origin is not allowed")



def _subscriber_portal_origin_guard(request: Request) -> None:
    allowed = {
        item.strip().rstrip("/")
        for item in os.environ.get("SUBSCRIBER_PORTAL_ALLOWED_ORIGINS", "").split(",")
        if item.strip()
    }
    origin = request.headers.get("origin", "").rstrip("/")
    if not allowed:
        raise HTTPException(
            status_code=503, detail="Subscriber portal origin policy is not configured",
        )
    if not origin or origin not in allowed:
        raise HTTPException(status_code=403, detail="Request origin is not allowed")


def _operator_cookie_secure() -> bool:
    value = os.environ.get("OPERATOR_COOKIE_SECURE", "true").strip().lower()
    if value not in {"true", "false"}:
        raise HTTPException(status_code=503, detail="Operator cookie policy is invalid")
    if value == "false" and os.environ.get("APP_ENV", "production").lower() not in {
        "development", "test"
    }:
        raise HTTPException(status_code=503, detail="Secure operator cookies are required")
    return value == "true"


def _operator_client_ip(request: Request) -> str:
    """Use the direct peer address; forwarded headers are never trusted implicitly."""
    return request.client.host if request.client else "unknown"


def _enforce_api_rate_limit(
    connection: psycopg.Connection, *, bucket: str, identifier: str,
    limit: int, window_seconds: int,
) -> None:
    """Apply a shared source/identity limit to RADIUS API operations."""
    key_hash = hashlib.sha256(
        f"api-rate-limit:{bucket}:{identifier}".encode()
    ).hexdigest()
    with connection.transaction():
        allowed, _remaining, retry_after = consume_api_rate_limit(
            connection, key_hash=key_hash, limit=limit,
            window_seconds=window_seconds,
        )
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many requests. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )


def _operator_mfa_enforced() -> bool:
    """Require MFA by default; permit password-only bootstrap only in non-production."""
    configured = os.environ.get("OPERATOR_MFA_ENFORCED", "true").strip().lower()
    if configured not in {"true", "false"}:
        raise HTTPException(status_code=503, detail="Operator MFA policy is invalid")
    if configured == "false" and os.environ.get("APP_ENV", "production").strip().lower() not in {
        "development", "test",
    }:
        raise HTTPException(status_code=503, detail="MFA cannot be disabled outside development")
    return configured == "true"


def _operator_principal_dependency(
    request: Request,
    connection: psycopg.Connection = _database_dependency,
) -> OperatorPrincipal:
    token = request.cookies.get("operator_session")
    if not token:
        raise HTTPException(status_code=401, detail="Operator authentication required")
    try:
        token_hash = hash_token(token)
    except ValueError:
        raise HTTPException(status_code=401, detail="Invalid operator session") from None
    row = resolve_operator_session(connection, token_hash=token_hash)
    if row is None:
        raise HTTPException(status_code=401, detail="Invalid or expired operator session")
    if _operator_mfa_enforced() and row[6] is None:
        raise HTTPException(status_code=401, detail="MFA verification is required for this session")
    return OperatorPrincipal(
        session_id=str(row[0]),
        user_id=str(row[1]),
        email=str(row[2]),
        tenant_id=str(row[3]),
        role=str(row[4]),
        csrf_token_hash=str(row[5]),
    )


def require_operator_permission(permission: str):
    """Build a fail-closed dependency for one explicit operator permission."""
    if not permission or ":" not in permission:
        raise ValueError("permission must use the resource:action format")

    def dependency(
        principal: OperatorPrincipal = _operator_principal_dependency_injected,
    ) -> OperatorPrincipal:
        if not principal.allows(permission):
            raise HTTPException(status_code=403, detail="Operator permission denied")
        return principal

    return dependency


_operator_principal_dependency_injected = Depends(_operator_principal_dependency)
_operator_sessions_read_dependency = Depends(
    require_operator_permission("sessions:read")
)
_operator_subscribers_read_dependency = Depends(
    require_operator_permission("subscribers:read")
)
_operator_billing_read_dependency = Depends(
    require_operator_permission("billing:read")
)
_operator_mfa_self_dependency = Depends(require_operator_permission("mfa:self"))
_operator_mfa_admin_dependency = Depends(require_operator_permission("mfa:admin"))
_operator_notifications_read_dependency = Depends(
    require_operator_permission("notifications:read")
)
_operator_notifications_replay_dependency = Depends(
    require_operator_permission("notifications:replay")
)


@app.post("/operator/login")
async def operator_login(
    request: Request,
    response: Response,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Authenticate an operator and issue opaque, tenant-bound browser cookies."""
    _operator_origin_guard(request)
    secure = _operator_cookie_secure()
    raw_body = await request.body()
    if len(raw_body) > 8192:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        payload = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid login request") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid login request")
    try:
        email = normalize_operator_email(payload.get("email", ""))
    except (AttributeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid login request") from None
    password = payload.get("password")
    if not isinstance(password, str) or not password or len(password) > 1024:
        raise HTTPException(status_code=400, detail="Invalid login request")
    requested_tenant = payload.get("tenant_id")
    if requested_tenant is not None:
        try:
            requested_tenant = str(UUID(requested_tenant))
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(status_code=400, detail="Invalid tenant selection") from None

    remote_ip = _operator_client_ip(request)
    ip_hash = hash_token(remote_ip)
    email_hash = hash_token(f"{email}:{ip_hash}")
    login_error: tuple[int, object] | None = None
    session_data: tuple[object, ...] | None = None
    login_mfa_data: tuple[str, dict[str, object]] | None = None
    login_totp_fallback: str | None = None
    login_recovery_fallback: str | None = None

    with connection.transaction():
        if operator_login_rate_limited(
            connection, email_hash=email_hash, ip_hash=ip_hash
        ):
            insert_operator_audit_event(
                connection, tenant_id=None, actor_user_id=None, actor_kind="system",
                action="auth.login.rate_limited", remote_ip=remote_ip,
                metadata={"scope": "rate_limit"},
            )
            login_error = (429, "Too many login attempts. Try again later.")
        else:
            rows = find_operator_memberships(connection, email=email)
            if not rows:
                burn_operator_password_verification(password)
                record_operator_login_failure(
                    connection, email_hash=email_hash, ip_hash=ip_hash
                )
                insert_operator_audit_event(
                    connection, tenant_id=None, actor_user_id=None, actor_kind="system",
                    action="auth.login.failed", remote_ip=remote_ip,
                    metadata={"reason": "invalid_credentials"},
                )
                login_error = (401, "Invalid email or password")
            else:
                user_id, canonical_email, password_hash, user_status = rows[0][:4]
                valid_password = verify_operator_password(password_hash, password)
                active_memberships = [
                    row for row in rows
                    if row[4] is not None and row[6] == "active"
                ]
                if not valid_password or user_status != "active" or not active_memberships:
                    record_operator_login_failure(
                        connection, email_hash=email_hash, ip_hash=ip_hash
                    )
                    insert_operator_audit_event(
                        connection, tenant_id=None, actor_user_id=None, actor_kind="system",
                        action="auth.login.failed", remote_ip=remote_ip,
                        metadata={"reason": "invalid_credentials"},
                    )
                    login_error = (401, "Invalid email or password")
                else:
                    selected = active_memberships
                    if requested_tenant is not None:
                        selected = [row for row in active_memberships if str(row[4]) == requested_tenant]
                        if not selected:
                            login_error = (403, "Tenant membership is not active")
                    elif len(active_memberships) > 1:
                        login_error = (
                            409,
                            {"message": "Tenant selection required",
                             "tenants": [{"tenant_id": str(row[4]), "role": str(row[5])}
                                         for row in active_memberships]},
                        )
                    if login_error is None:
                        membership = selected[0]
                        credential_ids = list_active_operator_webauthn_credential_ids(
                            connection, user_id=str(user_id),
                        )
                        if credential_ids:
                            challenge = generate_webauthn_challenge()
                            origin, rp_id = _operator_webauthn_config(request)
                            try:
                                options = json.loads(generate_authentication_options_json(
                                    rp_id=rp_id, challenge=challenge,
                                    allowed_credential_ids=credential_ids,
                                ))
                                if not isinstance(options, dict) or not isinstance(options.get("challenge"), str):
                                    raise TypeError("Malformed authentication options")
                                returned_challenge = _decode_webauthn_challenge(options["challenge"])
                                if not hmac.compare_digest(returned_challenge, challenge):
                                    raise ValueError("Authentication options challenge mismatch")
                            except (ValueError, TypeError, WebAuthnVerificationError):
                                raise HTTPException(
                                    status_code=503, detail="Unable to start passkey authentication",
                                ) from None
                            create_operator_login_mfa_challenge(
                                connection, user_id=str(user_id), tenant_id=str(membership[4]),
                                challenge_hash=hash_webauthn_challenge(challenge),
                                origin=origin, rp_id=rp_id,
                                expires_at=datetime.now(UTC) + timedelta(minutes=5),
                            )
                            clear_operator_login_failures(
                                connection, email_hash=email_hash, ip_hash=ip_hash,
                            )
                            insert_operator_audit_event(
                                connection, tenant_id=str(membership[4]), actor_user_id=str(user_id),
                                actor_kind="operator", action="auth.login.mfa_challenge_issued",
                                remote_ip=remote_ip, metadata={"method": "webauthn"},
                            )
                            encoded_challenge = base64.urlsafe_b64encode(challenge).rstrip(b"=").decode("ascii")
                            login_mfa_data = (encoded_challenge, options)
                            if find_active_operator_totp_factor(
                                connection, user_id=str(user_id),
                            ) is not None:
                                totp_challenge = generate_webauthn_challenge()
                                create_operator_login_mfa_challenge(
                                    connection, user_id=str(user_id), tenant_id=str(membership[4]),
                                    challenge_hash=hash_webauthn_challenge(totp_challenge),
                                    origin=origin, rp_id=rp_id,
                                    expires_at=datetime.now(UTC) + timedelta(minutes=5),
                                    method="totp",
                                )
                                login_totp_fallback = base64.urlsafe_b64encode(
                                    totp_challenge
                                ).rstrip(b"=").decode("ascii")

                            if has_available_operator_recovery_codes(connection, user_id=str(user_id)):
                                recovery_challenge = generate_webauthn_challenge()
                                create_operator_login_mfa_challenge(
                                    connection, user_id=str(user_id), tenant_id=str(membership[4]),
                                    challenge_hash=hash_webauthn_challenge(recovery_challenge),
                                    origin=origin, rp_id=rp_id,
                                    expires_at=datetime.now(UTC) + timedelta(minutes=5),
                                    method="recovery",
                                )
                                login_recovery_fallback = base64.urlsafe_b64encode(
                                    recovery_challenge
                                ).rstrip(b"=").decode("ascii")
                        else:
                            totp_factor = find_active_operator_totp_factor(
                                connection, user_id=str(user_id),
                            )
                            if totp_factor is not None:
                                challenge = generate_webauthn_challenge()
                                origin, rp_id = _operator_webauthn_config(request)
                                create_operator_login_mfa_challenge(
                                    connection, user_id=str(user_id), tenant_id=str(membership[4]),
                                    challenge_hash=hash_webauthn_challenge(challenge),
                                    origin=origin, rp_id=rp_id,
                                    expires_at=datetime.now(UTC) + timedelta(minutes=5),
                                    method="totp",
                                )
                                clear_operator_login_failures(
                                    connection, email_hash=email_hash, ip_hash=ip_hash,
                                )
                                insert_operator_audit_event(
                                    connection, tenant_id=str(membership[4]), actor_user_id=str(user_id),
                                    actor_kind="operator", action="auth.login.mfa_challenge_issued",
                                    remote_ip=remote_ip, metadata={"method": "totp"},
                                )
                                encoded_challenge = base64.urlsafe_b64encode(challenge).rstrip(b"=").decode("ascii")
                                login_mfa_data = (encoded_challenge, {"method": "totp"})
                                if has_available_operator_recovery_codes(connection, user_id=str(user_id)):
                                    recovery_challenge = generate_webauthn_challenge()
                                    create_operator_login_mfa_challenge(
                                        connection, user_id=str(user_id), tenant_id=str(membership[4]),
                                        challenge_hash=hash_webauthn_challenge(recovery_challenge),
                                        origin=origin, rp_id=rp_id,
                                        expires_at=datetime.now(UTC) + timedelta(minutes=5),
                                        method="recovery",
                                    )
                                    login_recovery_fallback = base64.urlsafe_b64encode(
                                        recovery_challenge
                                    ).rstrip(b"=").decode("ascii")
                            elif has_available_operator_recovery_codes(connection, user_id=str(user_id)):
                                challenge = generate_webauthn_challenge()
                                origin, rp_id = _operator_webauthn_config(request)
                                create_operator_login_mfa_challenge(
                                    connection, user_id=str(user_id), tenant_id=str(membership[4]),
                                    challenge_hash=hash_webauthn_challenge(challenge),
                                    origin=origin, rp_id=rp_id,
                                    expires_at=datetime.now(UTC) + timedelta(minutes=5),
                                    method="recovery",
                                )
                                clear_operator_login_failures(connection, email_hash=email_hash, ip_hash=ip_hash)
                                insert_operator_audit_event(
                                    connection, tenant_id=str(membership[4]), actor_user_id=str(user_id),
                                    actor_kind="operator", action="auth.login.mfa_challenge_issued",
                                    remote_ip=remote_ip, metadata={"method": "recovery"},
                                )
                                encoded_challenge = base64.urlsafe_b64encode(challenge).rstrip(b"=").decode("ascii")
                                login_mfa_data = (encoded_challenge, {"method": "recovery"})
                            else:
                                if _operator_mfa_enforced():
                                    insert_operator_audit_event(
                                        connection, tenant_id=str(membership[4]),
                                        actor_user_id=str(user_id), actor_kind="operator",
                                        action="auth.login.mfa_enrollment_required",
                                        remote_ip=remote_ip,
                                        metadata={"mfa_enforced": True, "session_issued": False},
                                    )
                                    login_error = (
                                        403,
                                        {"message": "MFA enrollment is required before operator access",
                                         "enrollment_required": True},
                                    )
                                else:
                                    # Temporary bootstrap path: accounts without an enrolled factor can enroll.
                                    # Production MFA enforcement remains disabled until bootstrap/recovery is complete.
                                    tokens = issue_session_tokens()
                                    existing_token = request.cookies.get("operator_session")
                                    if existing_token:
                                        try:
                                            revoke_operator_session(
                                                connection, token_hash=hash_token(existing_token)
                                            )
                                        except ValueError:
                                            pass
                                    session_id = create_operator_session(
                                        connection,
                                        user_id=str(user_id),
                                        tenant_id=str(membership[4]),
                                        token_hash=tokens.session_hash,
                                        csrf_token_hash=tokens.csrf_hash,
                                        expires_at=tokens.expires_at,
                                        remote_ip=remote_ip,
                                        user_agent=request.headers.get("user-agent"),
                                    )
                                    clear_operator_login_failures(
                                        connection, email_hash=email_hash, ip_hash=ip_hash
                                    )
                                    insert_operator_audit_event(
                                        connection,
                                        tenant_id=str(membership[4]),
                                        actor_user_id=str(user_id),
                                        actor_kind="operator",
                                        action="auth.login.succeeded",
                                        remote_ip=remote_ip,
                                        target_type="operator_session",
                                        target_id=session_id,
                                        metadata={"role": str(membership[5])},
                                    )
                                    session_data = (
                                        str(canonical_email), str(membership[4]), str(membership[5]),
                                        tokens, session_id,
                                    )

    if login_error is not None:
        raise HTTPException(status_code=login_error[0], detail=login_error[1])
    if login_mfa_data is not None:
        challenge, options = login_mfa_data
        if options.get("method") in {"totp", "recovery"}:
            result = {"mfa_required": True, "method": str(options["method"]), "challenge": challenge}
            if login_recovery_fallback is not None:
                result["recovery_fallback"] = {"method": "recovery", "challenge": login_recovery_fallback}
            return result
        result: dict[str, object] = {
            "mfa_required": True, "method": "webauthn",
            "challenge": challenge, "publicKey": options,
        }
        if login_totp_fallback is not None:
            result["totp_fallback"] = {"method": "totp", "challenge": login_totp_fallback}
        if login_recovery_fallback is not None:
            result["recovery_fallback"] = {"method": "recovery", "challenge": login_recovery_fallback}
        return result
    if session_data is None:
        raise HTTPException(status_code=401, detail="Invalid email or password")

    canonical_email, tenant_id, role, tokens, _session_id = session_data
    response.set_cookie(
        "operator_session", tokens.session_token, max_age=43200,
        httponly=True, secure=secure, samesite="lax", path="/",
    )
    response.set_cookie(
        "operator_csrf", tokens.csrf_token, max_age=43200,
        httponly=False, secure=secure, samesite="lax", path="/",
    )
    return {
        "operator": {"email": canonical_email, "tenant_id": tenant_id, "role": role},
        "csrf_token": tokens.csrf_token,
        "expires_at": tokens.expires_at.isoformat(),
    }




def _operator_csrf_guard(
    request: Request, principal: OperatorPrincipal, supplied_token: str | None,
) -> None:
    if not csrf_matches(
        supplied_header=supplied_token,
        csrf_cookie=request.cookies.get("operator_csrf"),
        stored_hash=principal.csrf_token_hash,
    ):
        raise HTTPException(status_code=403, detail="CSRF validation failed")


def _operator_webauthn_config(request: Request) -> tuple[str, str]:
    origin = request.headers.get("origin", "").rstrip("/")
    _operator_origin_guard(request)
    rp_id = os.environ.get("OPERATOR_WEBAUTHN_RP_ID", "").strip().lower().rstrip(".")
    if not rp_id or len(rp_id) > 253 or any(ch.isspace() for ch in rp_id):
        raise HTTPException(status_code=503, detail="WebAuthn relying-party policy is not configured")
    from urllib.parse import urlsplit

    host = (urlsplit(origin).hostname or "").lower().rstrip(".")
    if not host or not (host == rp_id or host.endswith("." + rp_id)):
        raise HTTPException(status_code=503, detail="WebAuthn origin and RP ID do not match")
    return origin, rp_id




def _operator_totp_key_provider(request: Request):
    """Load and cache the configured AWS KMS data-key provider, failing closed."""
    provider = getattr(request.app.state, "operator_totp_key_provider", None)
    if provider is not None:
        return provider
    try:
        from isp_radius.security.aws_kms import AwsKmsDataKeyProvider

        provider = AwsKmsDataKeyProvider.from_environment()
    except (ImportError, RuntimeError, ValueError):
        raise HTTPException(
            status_code=503, detail="TOTP encryption service is not configured",
        ) from None
    request.app.state.operator_totp_key_provider = provider
    return provider

def _decode_webauthn_challenge(value: object) -> bytes:
    if not isinstance(value, str) or not 22 <= len(value) <= 128:
        raise HTTPException(status_code=400, detail="Invalid WebAuthn challenge")
    try:
        encoded = value.encode("ascii")
        decoded = base64.b64decode(
            encoded + b"=" * (-len(encoded) % 4), altchars=b"-_", validate=True,
        )
    except (UnicodeEncodeError, binascii.Error, ValueError):
        raise HTTPException(status_code=400, detail="Invalid WebAuthn challenge") from None
    if len(decoded) != 32:
        raise HTTPException(status_code=400, detail="Invalid WebAuthn challenge")
    return decoded


@app.post("/operator/login/webauthn/verify")
async def operator_login_webauthn_verify(
    request: Request,
    response: Response,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Complete password-plus-passkey login before issuing any operator session."""
    _operator_origin_guard(request)
    secure = _operator_cookie_secure()
    origin, rp_id = _operator_webauthn_config(request)
    raw_body = await request.body()
    if len(raw_body) > 16384:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        payload = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid passkey response") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("credential"), dict):
        raise HTTPException(status_code=400, detail="Invalid passkey response")
    challenge = _decode_webauthn_challenge(payload.get("challenge"))
    challenge_hash = hash_webauthn_challenge(challenge)
    credential = payload["credential"]
    encoded_credential_id = credential.get("rawId") or credential.get("id")
    if not isinstance(encoded_credential_id, str) or not 2 <= len(encoded_credential_id) <= 1400:
        raise HTTPException(status_code=400, detail="Invalid passkey credential ID")
    try:
        raw_id = base64.b64decode(
            encoded_credential_id.encode("ascii")
            + b"=" * (-len(encoded_credential_id) % 4), altchars=b"-_", validate=True,
        )
        encoded_id = credential.get("id")
        decoded_id = (
            base64.b64decode(
                encoded_id.encode("ascii") + b"=" * (-len(encoded_id) % 4),
                altchars=b"-_", validate=True,
            )
            if isinstance(encoded_id, str) else raw_id
        )
    except (UnicodeEncodeError, binascii.Error, ValueError):
        raise HTTPException(status_code=400, detail="Invalid passkey credential ID") from None
    if not raw_id or len(raw_id) > 1024 or decoded_id != raw_id:
        raise HTTPException(status_code=400, detail="Invalid passkey credential ID")

    login_error: tuple[int, str] | None = None
    session_data: tuple[object, ...] | None = None
    with connection.transaction():
        pending = find_pending_operator_login_mfa_challenge(
            connection, challenge_hash=challenge_hash, origin=origin, rp_id=rp_id,
        )
        if pending is None:
            login_error = (400, "Passkey login challenge is invalid or expired")
        else:
            challenge_id, user_id, tenant_id = pending
            credential_row = find_active_operator_webauthn_credential(
                connection, credential_id=raw_id,
            )
            if credential_row is None or str(credential_row[1]) != str(user_id):
                record_operator_mfa_challenge_failure(connection, challenge_hash=challenge_hash)
                insert_operator_audit_event(
                    connection, tenant_id=str(tenant_id), actor_user_id=str(user_id),
                    actor_kind="operator", action="auth.login.mfa_failed",
                    remote_ip=_operator_client_ip(request), metadata={"method": "webauthn"},
                )
                login_error = (401, "Passkey authentication failed")
            else:
                try:
                    verified = verify_webauthn_authentication(
                        credential=credential,
                        expected_challenge=challenge,
                        expected_origin=origin,
                        rp_id=rp_id,
                        credential_public_key=credential_row[2],
                        credential_current_sign_count=int(credential_row[3]),
                        require_user_verification=True,
                    )
                except (WebAuthnVerificationError, ValueError):
                    record_operator_mfa_challenge_failure(connection, challenge_hash=challenge_hash)
                    insert_operator_audit_event(
                        connection, tenant_id=str(tenant_id), actor_user_id=str(user_id),
                        actor_kind="operator", action="auth.login.mfa_failed",
                        remote_ip=_operator_client_ip(request), metadata={"method": "webauthn"},
                    )
                    login_error = (401, "Passkey authentication failed")
                else:
                    consumed = consume_operator_login_mfa_challenge(
                        connection, challenge_hash=challenge_hash, origin=origin, rp_id=rp_id,
                    )
                    if (
                        consumed is None or str(consumed[0]) != str(challenge_id)
                        or str(consumed[1]) != str(user_id) or str(consumed[2]) != str(tenant_id)
                    ):
                        login_error = (409, "Passkey login challenge was already used")
                    elif not update_operator_webauthn_credential_after_assertion(
                        connection, credential_row_id=str(credential_row[0]),
                        user_id=str(user_id), new_sign_count=verified.new_sign_count,
                        backup_eligible=verified.device_type == "multi_device",
                        backup_state=verified.backed_up,
                    ):
                        login_error = (401, "Passkey credential is no longer active")
                    else:
                        revoke_operator_mfa_challenges(connection, user_id=str(user_id))
                        membership = find_operator_tenant_membership(
                            connection, user_id=str(user_id), tenant_id=str(tenant_id),
                        )
                        if membership is None:
                            login_error = (403, "Tenant membership is no longer active")
                        else:
                            canonical_email, role = membership
                            tokens = issue_session_tokens()
                            existing_token = request.cookies.get("operator_session")
                            if existing_token:
                                try:
                                    revoke_operator_session(
                                        connection, token_hash=hash_token(existing_token),
                                    )
                                except ValueError:
                                    pass
                            session_id = create_operator_session(
                                connection, user_id=str(user_id), tenant_id=str(tenant_id),
                                token_hash=tokens.session_hash, csrf_token_hash=tokens.csrf_hash,
                                expires_at=tokens.expires_at, remote_ip=_operator_client_ip(request),
                                user_agent=request.headers.get("user-agent"),
                                mfa_verified_at=datetime.now(UTC),
                            )
                            insert_operator_audit_event(
                                connection, tenant_id=str(tenant_id), actor_user_id=str(user_id),
                                actor_kind="operator", action="auth.login.succeeded",
                                remote_ip=_operator_client_ip(request), target_type="operator_session",
                                target_id=session_id,
                                metadata={"role": str(role), "method": "webauthn",
                                          "credential_id_sha256": hashlib.sha256(raw_id).hexdigest()},
                            )
                            session_data = (str(canonical_email), str(tenant_id), str(role), tokens)

    if login_error is not None:
        raise HTTPException(status_code=login_error[0], detail=login_error[1])
    if session_data is None:
        raise HTTPException(status_code=401, detail="Passkey authentication failed")
    canonical_email, tenant_id, role, tokens = session_data
    response.set_cookie(
        "operator_session", tokens.session_token, max_age=43200,
        httponly=True, secure=secure, samesite="lax", path="/",
    )
    response.set_cookie(
        "operator_csrf", tokens.csrf_token, max_age=43200,
        httponly=False, secure=secure, samesite="lax", path="/",
    )
    return {
        "operator": {"email": canonical_email, "tenant_id": tenant_id, "role": role},
        "csrf_token": tokens.csrf_token,
        "expires_at": tokens.expires_at.isoformat(),
    }


@app.post("/operator/login/totp/verify")
async def operator_login_totp_verify(
    request: Request,
    response: Response,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Verify a tenant-bound TOTP challenge before issuing an operator session."""
    _operator_origin_guard(request)
    secure = _operator_cookie_secure()
    origin, rp_id = _operator_webauthn_config(request)
    raw_body = await request.body()
    if len(raw_body) > 4096:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        payload = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid TOTP response") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid TOTP response")
    challenge = _decode_webauthn_challenge(payload.get("challenge"))
    code = payload.get("code")
    if not isinstance(code, str) or len(code) > 16:
        raise HTTPException(status_code=400, detail="Invalid TOTP response")
    challenge_hash = hash_webauthn_challenge(challenge)

    with connection.transaction():
        pending = find_pending_operator_login_mfa_challenge(
            connection, challenge_hash=challenge_hash, origin=origin, rp_id=rp_id, method="totp",
        )
        if pending is None:
            raise HTTPException(status_code=400, detail="TOTP login challenge is invalid or expired")
        challenge_id, user_id, tenant_id = pending
        factor = find_active_operator_totp_factor(connection, user_id=str(user_id))
    if factor is None:
        raise HTTPException(status_code=401, detail="TOTP authentication failed")

    try:
        secret = decrypt_totp_secret(
            EncryptedTOTPSecret(
                ciphertext=bytes(factor[2]), nonce=bytes(factor[3]),
                wrapped_data_key=bytes(factor[4]), key_version=str(factor[5]),
            ),
            user_id=str(user_id), factor_id=str(factor[0]),
            key_provider=_operator_totp_key_provider(request),
        )
        accepted_step = verify_totp(secret, code)
    except Exception:  # noqa: BLE001 - normalize third-party KMS and crypto failures.
        raise HTTPException(status_code=503, detail="TOTP verification service is unavailable") from None

    if accepted_step is None:
        with connection.transaction():
            record_operator_mfa_challenge_failure(connection, challenge_hash=challenge_hash)
            insert_operator_audit_event(
                connection, tenant_id=str(tenant_id), actor_user_id=str(user_id),
                actor_kind="operator", action="auth.login.mfa_failed",
                remote_ip=_operator_client_ip(request), metadata={"method": "totp"},
            )
        raise HTTPException(status_code=401, detail="TOTP authentication failed")

    login_error: tuple[int, str] | None = None
    session_data: tuple[object, ...] | None = None
    with connection.transaction():
        locked = find_pending_operator_login_mfa_challenge(
            connection, challenge_hash=challenge_hash, origin=origin, rp_id=rp_id, method="totp",
        )
        if (
            locked is None or str(locked[0]) != str(challenge_id)
            or str(locked[1]) != str(user_id) or str(locked[2]) != str(tenant_id)
        ):
            login_error = (409, "TOTP login challenge was already used")
        elif not accept_operator_totp_step(
            connection, factor_id=str(factor[0]), user_id=str(user_id), time_step=accepted_step,
        ):
            record_operator_mfa_challenge_failure(connection, challenge_hash=challenge_hash)
            login_error = (401, "TOTP authentication failed")
        else:
            consumed = consume_operator_login_mfa_challenge(
                connection, challenge_hash=challenge_hash, origin=origin,
                rp_id=rp_id, method="totp",
            )
            if consumed is None:
                login_error = (409, "TOTP login challenge was already used")
            else:
                revoke_operator_mfa_challenges(connection, user_id=str(user_id))
                membership = find_operator_tenant_membership(
                    connection, user_id=str(user_id), tenant_id=str(tenant_id),
                )
                if membership is None:
                    login_error = (403, "Tenant membership is no longer active")
                else:
                    canonical_email, role = membership
                    tokens = issue_session_tokens()
                    session_id = create_operator_session(
                        connection, user_id=str(user_id), tenant_id=str(tenant_id),
                        token_hash=tokens.session_hash, csrf_token_hash=tokens.csrf_hash,
                        expires_at=tokens.expires_at, remote_ip=_operator_client_ip(request),
                        user_agent=request.headers.get("user-agent"),
                        mfa_verified_at=datetime.now(UTC),
                    )
                    insert_operator_audit_event(
                        connection, tenant_id=str(tenant_id), actor_user_id=str(user_id),
                        actor_kind="operator", action="auth.login.succeeded",
                        remote_ip=_operator_client_ip(request), target_type="operator_session",
                        target_id=session_id, metadata={"role": str(role), "method": "totp"},
                    )
                    session_data = (str(canonical_email), str(tenant_id), str(role), tokens)

    if login_error is not None:
        raise HTTPException(status_code=login_error[0], detail=login_error[1])
    if session_data is None:
        raise HTTPException(status_code=401, detail="TOTP authentication failed")
    canonical_email, tenant_id, role, tokens = session_data
    response.set_cookie(
        "operator_session", tokens.session_token, max_age=43200,
        httponly=True, secure=secure, samesite="lax", path="/",
    )
    response.set_cookie(
        "operator_csrf", tokens.csrf_token, max_age=43200,
        httponly=False, secure=secure, samesite="lax", path="/",
    )
    return {
        "operator": {"email": canonical_email, "tenant_id": tenant_id, "role": role},
        "csrf_token": tokens.csrf_token,
        "expires_at": tokens.expires_at.isoformat(),
    }


@app.post("/operator/totp/enroll")
async def operator_totp_enroll(
    request: Request,
    x_csrf_token: str | None = Header(default=None),
    principal: OperatorPrincipal = _operator_mfa_self_dependency,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Create an encrypted pending TOTP factor after password re-authentication."""
    _operator_csrf_guard(request, principal, x_csrf_token)
    raw_body = await request.body()
    if len(raw_body) > 4096:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        payload = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid TOTP enrollment request") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid TOTP enrollment request")
    password = payload.get("password")
    password_row = find_operator_password_hash(connection, user_id=principal.user_id)
    if (
        not isinstance(password, str) or not password or len(password) > 1024
        or password_row is None or password_row[1] != "active"
        or not verify_operator_password(password_row[0], password)
    ):
        raise HTTPException(status_code=401, detail="Password re-authentication failed")

    factor_id = str(uuid4())
    secret = generate_totp_secret()
    try:
        encrypted = encrypt_totp_secret(
            secret, user_id=principal.user_id, factor_id=factor_id,
            key_provider=_operator_totp_key_provider(request),
        )
    except Exception:  # noqa: BLE001 - normalize third-party KMS and crypto failures.
        raise HTTPException(status_code=503, detail="TOTP encryption service is unavailable") from None
    with connection.transaction():
        create_operator_totp_factor(
            connection, factor_id=factor_id, user_id=principal.user_id,
            ciphertext=encrypted.ciphertext, nonce=encrypted.nonce,
            wrapped_data_key=encrypted.wrapped_data_key, key_version=encrypted.key_version,
            pending_expires_at=datetime.now(UTC) + timedelta(minutes=10),
        )
        insert_operator_audit_event(
            connection, tenant_id=principal.tenant_id, actor_user_id=principal.user_id,
            actor_kind="operator", action="auth.totp.enrollment.started",
            remote_ip=_operator_client_ip(request), metadata={"method": "totp"},
        )
    return {
        "factor_id": factor_id, "secret": secret,
        "provisioning_uri": totp_provisioning_uri(
            secret, account_name=principal.email,
            issuer=os.environ.get("OPERATOR_TOTP_ISSUER", "ISP RADIUS"),
        ),
        "expires_in_seconds": 600,
    }


@app.post("/operator/totp/enroll/verify")
async def operator_totp_enroll_verify(
    request: Request,
    x_csrf_token: str | None = Header(default=None),
    principal: OperatorPrincipal = _operator_mfa_self_dependency,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Activate a pending TOTP factor only after a valid authenticator code."""
    _operator_csrf_guard(request, principal, x_csrf_token)
    raw_body = await request.body()
    if len(raw_body) > 4096:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        payload = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid TOTP enrollment response") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid TOTP enrollment response")
    try:
        factor_id = str(UUID(payload.get("factor_id")))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=400, detail="Invalid TOTP factor") from None
    code = payload.get("code")
    if not isinstance(code, str) or len(code) > 16:
        raise HTTPException(status_code=400, detail="Invalid TOTP code")
    factor = find_pending_operator_totp_factor(
        connection, factor_id=factor_id, user_id=principal.user_id,
    )
    if factor is None:
        raise HTTPException(status_code=400, detail="TOTP enrollment is invalid or expired")
    try:
        secret = decrypt_totp_secret(
            EncryptedTOTPSecret(
                ciphertext=bytes(factor[2]), nonce=bytes(factor[3]),
                wrapped_data_key=bytes(factor[4]), key_version=str(factor[5]),
            ),
            user_id=principal.user_id, factor_id=factor_id,
            key_provider=_operator_totp_key_provider(request),
        )
        accepted_step = verify_totp(secret, code)
    except Exception:  # noqa: BLE001 - normalize third-party KMS and crypto failures.
        raise HTTPException(status_code=503, detail="TOTP verification service is unavailable") from None
    if accepted_step is None:
        with connection.transaction():
            record_operator_totp_enrollment_failure(
                connection, factor_id=factor_id, user_id=principal.user_id,
            )
            insert_operator_audit_event(
                connection, tenant_id=principal.tenant_id, actor_user_id=principal.user_id,
                actor_kind="operator", action="auth.totp.enrollment.failed",
                remote_ip=_operator_client_ip(request), metadata={"method": "totp"},
            )
        raise HTTPException(status_code=401, detail="TOTP code is invalid")
    with connection.transaction():
        activated = activate_operator_totp_factor(
            connection, factor_id=factor_id, user_id=principal.user_id,
            accepted_step=accepted_step,
        )
        if not activated:
            raise HTTPException(status_code=409, detail="TOTP enrollment has expired or changed")
        insert_operator_audit_event(
            connection, tenant_id=principal.tenant_id, actor_user_id=principal.user_id,
            actor_kind="operator", action="auth.totp.enrollment.succeeded",
            remote_ip=_operator_client_ip(request), metadata={"method": "totp"},
        )
    return {"status": "active", "method": "totp"}


@app.post("/operator/recovery-codes/generate")
async def operator_recovery_codes_generate(
    request: Request,
    x_csrf_token: str | None = Header(default=None),
    principal: OperatorPrincipal = _operator_mfa_self_dependency,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Replace the recovery batch after password re-authentication; show plaintext once."""
    _operator_csrf_guard(request, principal, x_csrf_token)
    if not operator_session_recently_mfa_verified(
        connection, session_id=principal.session_id, max_age_seconds=600,
    ):
        raise HTTPException(status_code=403, detail="Recent MFA verification is required")
    raw = await request.body()
    if len(raw) > 4096:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid recovery-code request") from None
    if not isinstance(payload, dict) or payload.get("acknowledge_secure_storage") is not True:
        raise HTTPException(status_code=400, detail="Secure storage acknowledgement is required")
    password = payload.get("password")
    password_row = find_operator_password_hash(connection, user_id=principal.user_id)
    if (
        not isinstance(password, str) or not password or len(password) > 1024
        or password_row is None or password_row[1] != "active"
        or not verify_operator_password(password_row[0], password)
    ):
        raise HTTPException(status_code=401, detail="Password re-authentication failed")
    codes = generate_recovery_codes()
    batch_id = str(uuid4())
    with connection.transaction():
        replace_operator_recovery_codes(
            connection, user_id=principal.user_id, batch_id=batch_id,
            code_hashes=[hash_recovery_code(code) for code in codes],
        )
        insert_operator_audit_event(
            connection, tenant_id=principal.tenant_id, actor_user_id=principal.user_id,
            actor_kind="operator", action="auth.recovery_codes.generated",
            remote_ip=_operator_client_ip(request), target_type="operator_mfa_recovery_batch",
            target_id=batch_id, metadata={"count": 10, "display": "once", "severity": "high"},
        )
    return {"batch_id": batch_id, "codes": list(codes), "display_once": True}


@app.post("/operator/login/recovery/verify")
async def operator_login_recovery_verify(
    request: Request,
    response: Response,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Redeem one code against the short-lived login challenge, exactly once."""
    _operator_origin_guard(request)
    secure = _operator_cookie_secure()
    origin, rp_id = _operator_webauthn_config(request)
    raw = await request.body()
    if len(raw) > 4096:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise TypeError("invalid recovery request")
        challenge = _decode_webauthn_challenge(payload.get("challenge"))
        code_hash = hash_recovery_code(payload.get("code"))
    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError, TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid recovery request") from None
    digest = hash_webauthn_challenge(challenge)
    failure: tuple[int, str] | None = None
    session_data: tuple[object, ...] | None = None
    with connection.transaction():
        pending = find_pending_operator_login_mfa_challenge(
            connection, challenge_hash=digest, origin=origin, rp_id=rp_id, method="recovery",
        )
        if pending is None:
            failure = (400, "Recovery challenge is invalid or expired")
        else:
            _challenge_id, user_id, tenant_id = pending
            batch_id = consume_operator_recovery_code(
                connection, user_id=str(user_id), code_hash=code_hash,
            )
            if batch_id is None:
                record_operator_mfa_challenge_failure(connection, challenge_hash=digest)
                insert_operator_audit_event(
                    connection, tenant_id=str(tenant_id), actor_user_id=str(user_id),
                    actor_kind="operator", action="auth.recovery_code.failed",
                    remote_ip=_operator_client_ip(request),
                    metadata={"reason": "invalid_or_used", "severity": "high"},
                )
                failure = (401, "Recovery code is invalid or already used")
            else:
                consumed = consume_operator_login_mfa_challenge(
                    connection, challenge_hash=digest, origin=origin, rp_id=rp_id,
                    method="recovery",
                )
                if consumed is None:
                    failure = (409, "Recovery challenge was already used")
                else:
                    membership = find_operator_tenant_membership(
                        connection, user_id=str(user_id), tenant_id=str(tenant_id),
                    )
                    if membership is None:
                        raise HTTPException(status_code=401, detail="Operator membership is no longer active")
                    revoke_operator_mfa_challenges(connection, user_id=str(user_id))
                    revoke_operator_sessions_for_user(connection, user_id=str(user_id))
                    tokens = issue_session_tokens()
                    create_operator_session(
                        connection, user_id=str(user_id), tenant_id=str(tenant_id),
                        token_hash=tokens.session_hash, csrf_token_hash=tokens.csrf_hash,
                        expires_at=tokens.expires_at, remote_ip=_operator_client_ip(request),
                        user_agent=request.headers.get("user-agent"),
                        mfa_verified_at=datetime.now(UTC),
                    )
                    insert_operator_audit_event(
                        connection, tenant_id=str(tenant_id), actor_user_id=str(user_id),
                        actor_kind="operator", action="auth.recovery_code.redeemed",
                        remote_ip=_operator_client_ip(request),
                        target_type="operator_mfa_recovery_batch", target_id=str(batch_id),
                        metadata={"prior_sessions_revoked": True, "severity": "high"},
                    )
                    enqueue_operator_security_notification(
                        connection, notification_id=str(uuid4()),
                        tenant_id=str(tenant_id), recipient_user_id=str(user_id),
                        event_type="mfa.recovery_code.redeemed",
                        dedupe_key=f"recovery-redeemed:{batch_id}:{digest}",
                        payload={"batch_id": str(batch_id), "action": "review_account_activity"},
                    )
                    session_data = (str(membership[0]), str(tenant_id), str(membership[1]), tokens)
    if failure is not None:
        raise HTTPException(status_code=failure[0], detail=failure[1])
    if session_data is None:
        raise HTTPException(status_code=401, detail="Recovery authentication failed")
    email, tenant_id, role, tokens = session_data
    response.set_cookie("operator_session", tokens.session_token, max_age=43200,
        httponly=True, secure=secure, samesite="lax", path="/")
    response.set_cookie("operator_csrf", tokens.csrf_token, max_age=43200,
        httponly=False, secure=secure, samesite="lax", path="/")
    return {
        "operator": {"email": email, "tenant_id": tenant_id, "role": role},
        "csrf_token": tokens.csrf_token, "expires_at": tokens.expires_at.isoformat(),
    }

@app.post("/operator/mfa/reset-requests")
async def operator_mfa_reset_request(
    request: Request,
    x_csrf_token: str | None = Header(default=None),
    principal: OperatorPrincipal = _operator_mfa_admin_dependency,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Request a high-risk reset that requires a second owner/admin."""
    _operator_csrf_guard(request, principal, x_csrf_token)
    if not operator_session_recently_mfa_verified(
        connection, session_id=principal.session_id, max_age_seconds=600,
    ):
        raise HTTPException(status_code=403, detail="Recent MFA verification is required")
    try:
        payload = await request.json()
        target = str(UUID(payload.get("target_user_id")))
        reason = payload.get("reason")
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=400, detail="Invalid reset request") from None
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
        raise HTTPException(status_code=400, detail="A reason of 1 to 500 characters is required")
    request_id = str(uuid4())
    with connection.transaction():
        created = create_operator_factor_reset_request(
            connection, request_id=request_id, tenant_id=principal.tenant_id,
            target_user_id=target, requester_user_id=principal.user_id,
            reason=reason, expires_at=datetime.now(UTC) + timedelta(hours=24),
        )
        if not created:
            raise HTTPException(status_code=400, detail="Target must be another active tenant member")
        insert_operator_audit_event(
            connection, tenant_id=principal.tenant_id, actor_user_id=principal.user_id,
            actor_kind="operator", action="auth.mfa.reset.requested",
            remote_ip=_operator_client_ip(request), target_type="operator_mfa_reset_request",
            target_id=request_id, metadata={"reason": reason, "severity": "high"},
        )
        enqueue_operator_security_notification(
            connection, notification_id=str(uuid4()), tenant_id=principal.tenant_id,
            recipient_user_id=target, event_type="mfa.factor_reset.requested",
            dedupe_key=f"factor-reset-requested:{request_id}",
            payload={"request_id": request_id, "reason": reason},
        )
    return {"request_id": request_id, "status": "pending", "expires_in_seconds": 86400}


@app.post("/operator/mfa/reset-requests/{request_id}/approve")
async def operator_mfa_reset_approve(
    request_id: str,
    request: Request,
    x_csrf_token: str | None = Header(default=None),
    principal: OperatorPrincipal = _operator_mfa_admin_dependency,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """A different active owner/admin approves and executes the reset atomically."""
    _operator_csrf_guard(request, principal, x_csrf_token)
    if not operator_session_recently_mfa_verified(
        connection, session_id=principal.session_id, max_age_seconds=600,
    ):
        raise HTTPException(status_code=403, detail="Recent MFA verification is required")
    try:
        normalized = str(UUID(request_id))
        payload = await request.json()
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=400, detail="Invalid reset approval request") from None
    password = payload.get("password") if isinstance(payload, dict) else None
    password_row = find_operator_password_hash(connection, user_id=principal.user_id)
    if (
        not isinstance(password, str) or not password or len(password) > 1024
        or password_row is None or password_row[1] != "active"
        or not verify_operator_password(password_row[0], password)
    ):
        raise HTTPException(status_code=401, detail="Password re-authentication failed")
    with connection.transaction():
        target = approve_operator_factor_reset(
            connection, request_id=normalized, tenant_id=principal.tenant_id,
            approver_user_id=principal.user_id,
        )
        if target is None:
            raise HTTPException(status_code=409, detail="Request expired, unavailable, or self-approval denied")
        insert_operator_audit_event(
            connection, tenant_id=principal.tenant_id, actor_user_id=principal.user_id,
            actor_kind="operator", action="auth.mfa.reset.approved_and_executed",
            remote_ip=_operator_client_ip(request), target_type="operator_user",
            target_id=target, metadata={"request_id": normalized, "severity": "high"},
        )
        enqueue_operator_security_notification(
            connection, notification_id=str(uuid4()), tenant_id=principal.tenant_id,
            recipient_user_id=target, event_type="mfa.factor_reset.completed",
            dedupe_key=f"factor-reset-completed:{normalized}",
            payload={"request_id": normalized, "action": "enroll_new_factor"},
        )
    return {"status": "completed", "target_user_id": target, "reauthentication_required": True}



def _operator_provisioning_context_dependency(
    authorization: str | None = Header(default=None),
    connection: psycopg.Connection = _database_dependency,
) -> tuple[str, str, str, str, str, str]:
    """Resolve a bearer-only enrollment context, never a normal operator session."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="MFA enrollment context required")
    token = authorization[7:].strip()
    try:
        token_hash = hash_provisioning_token(token)
    except (ValueError, UnicodeEncodeError):
        raise HTTPException(status_code=401, detail="Invalid MFA enrollment context") from None
    row = resolve_operator_provisioning_session(connection, token_hash=token_hash)
    if row is None:
        raise HTTPException(status_code=401, detail="MFA enrollment context expired or consumed")
    return tuple(str(value) for value in row)  # type: ignore[return-value]


@app.post("/operator/mfa/provisioning-invitations")
async def operator_mfa_provisioning_invitation(
    request: Request,
    x_csrf_token: str | None = Header(default=None),
    principal: OperatorPrincipal = _operator_mfa_admin_dependency,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Issue a short-lived first-factor invitation under MFA and password re-authentication."""
    _operator_origin_guard(request)
    _operator_csrf_guard(request, principal, x_csrf_token)
    if not operator_session_recently_mfa_verified(
        connection, session_id=principal.session_id, max_age_seconds=600,
    ):
        raise HTTPException(status_code=403, detail="Recent MFA verification is required")
    try:
        payload = await request.json()
        target_user_id = str(UUID(payload.get("target_user_id")))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=400, detail="Invalid provisioning request") from None
    password = payload.get("password") if isinstance(payload, dict) else None
    password_row = find_operator_password_hash(connection, user_id=principal.user_id)
    if (
        not isinstance(password, str) or not password or len(password) > 1024
        or password_row is None or password_row[1] != "active"
        or not verify_operator_password(password_row[0], password)
    ):
        raise HTTPException(status_code=401, detail="Password re-authentication failed")

    invitation_id = str(uuid4())
    invitation_token = generate_provisioning_token()
    with connection.transaction():
        created = issue_operator_provisioning_invitation(
            connection, invitation_id=invitation_id, tenant_id=principal.tenant_id,
            target_user_id=target_user_id, issuer_user_id=principal.user_id,
            token_hash=hash_provisioning_token(invitation_token),
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )
        if not created:
            raise HTTPException(
                status_code=409,
                detail="Target is not an eligible active member or already has an active MFA factor",
            )
        insert_operator_audit_event(
            connection, tenant_id=principal.tenant_id, actor_user_id=principal.user_id,
            actor_kind="operator", action="auth.mfa.provisioning_invitation.issued",
            remote_ip=_operator_client_ip(request), target_type="operator_user",
            target_id=target_user_id,
            metadata={"invitation_id": invitation_id, "severity": "high", "expires_in_seconds": 900},
        )
    approval_required = find_operator_provisioning_invitation_approval_required(
        connection, invitation_id=invitation_id, tenant_id=principal.tenant_id,
    )
    if approval_required is None:
        raise HTTPException(status_code=500, detail="Provisioning invitation state unavailable")
    if approval_required:
        with connection.transaction():
            enqueue_operator_security_notification(
                connection, notification_id=str(uuid4()), tenant_id=principal.tenant_id,
                recipient_user_id=target_user_id,
                event_type="mfa.privileged_provisioning.pending_approval",
                dedupe_key=f"privileged-provisioning-pending:{invitation_id}",
                payload={"invitation_id": invitation_id},
            )
    return {
        "invitation_id": invitation_id,
        "invitation_token": invitation_token,
        "approval_required": approval_required,
        "expires_in_seconds": 900,
        "display_once": True,
    }




@app.get("/operator/recovery-codes/status")
async def operator_recovery_codes_status(
    principal: OperatorPrincipal = _operator_mfa_self_dependency,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, int]:
    """Expose only the signed-in operator's remaining recovery-code count."""
    return {
        "remaining": count_available_operator_recovery_codes(
            connection, user_id=principal.user_id,
        ),
    }


@app.get("/operator/mfa/reset-requests/pending")
async def operator_mfa_reset_requests_pending(
    principal: OperatorPrincipal = _operator_mfa_admin_dependency,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """List tenant-scoped pending recovery resets for active administrators."""
    rows = list_operator_mfa_reset_requests(
        connection, tenant_id=principal.tenant_id, limit=50,
    )
    return {
        "items": [
            {
                "request_id": str(row[0]), "target_user_id": str(row[1]),
                "target_email": str(row[2]), "requester_user_id": str(row[3]),
                "requester_email": str(row[4]), "reason": str(row[5]),
                "requested_at": row[6].isoformat(), "expires_at": row[7].isoformat(),
            }
            for row in rows
        ],
    }


@app.get("/operator/mfa/provisioning/pending-approvals")
async def operator_mfa_provisioning_pending_approvals(
    principal: OperatorPrincipal = _operator_mfa_admin_dependency,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """List privileged first-factor invitations awaiting a second administrator."""
    rows = list_operator_provisioning_approvals(
        connection, tenant_id=principal.tenant_id, limit=50,
    )
    return {
        "items": [
            {
                "invitation_id": str(row[0]), "target_user_id": str(row[1]),
                "target_email": str(row[2]), "issuer_user_id": str(row[3]),
                "issuer_email": str(row[4]), "created_at": row[5].isoformat(),
                "expires_at": row[6].isoformat(),
            }
            for row in rows
        ],
    }


@app.post("/operator/mfa/provisioning-invitations/{invitation_id}/approve")
async def operator_mfa_provisioning_invitation_approve(
    invitation_id: str,
    request: Request,
    x_csrf_token: str | None = Header(default=None),
    principal: OperatorPrincipal = _operator_mfa_admin_dependency,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Require a second distinct administrator, recent MFA and fresh password."""
    _operator_csrf_guard(request, principal, x_csrf_token)
    if not operator_session_recently_mfa_verified(
        connection, session_id=principal.session_id, max_age_seconds=600,
    ):
        raise HTTPException(status_code=403, detail="Recent MFA verification is required")
    try:
        normalized = str(UUID(invitation_id))
        payload = await request.json()
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=400, detail="Invalid provisioning approval request") from None
    password = payload.get("password") if isinstance(payload, dict) else None
    password_row = find_operator_password_hash(connection, user_id=principal.user_id)
    if (
        not isinstance(password, str) or not password or len(password) > 1024
        or password_row is None or password_row[1] != "active"
        or not verify_operator_password(password_row[0], password)
    ):
        raise HTTPException(status_code=401, detail="Password re-authentication failed")
    with connection.transaction():
        target = approve_operator_provisioning_invitation(
            connection, invitation_id=normalized, tenant_id=principal.tenant_id,
            approver_user_id=principal.user_id,
        )
        if target is None:
            raise HTTPException(
                status_code=409,
                detail="Invitation expired, unavailable, or issuer/approver/target are not distinct",
            )
        insert_operator_audit_event(
            connection, tenant_id=principal.tenant_id, actor_user_id=principal.user_id,
            actor_kind="operator", action="auth.mfa.privileged_provisioning.approved",
            remote_ip=_operator_client_ip(request), target_type="operator_user",
            target_id=target,
            metadata={"invitation_id": normalized, "severity": "high"},
        )
        enqueue_operator_security_notification(
            connection, notification_id=str(uuid4()), tenant_id=principal.tenant_id,
            recipient_user_id=target,
            event_type="mfa.privileged_provisioning.approved",
            dedupe_key=f"privileged-provisioning-approved:{normalized}",
            payload={"invitation_id": normalized, "action": "complete_first_factor_enrollment"},
        )
    return {"status": "approved", "target_user_id": target}


@app.post("/operator/mfa/provisioning-invitations/{invitation_id}/revoke")
async def operator_mfa_provisioning_invitation_revoke(
    invitation_id: str,
    request: Request,
    x_csrf_token: str | None = Header(default=None),
    principal: OperatorPrincipal = _operator_mfa_admin_dependency,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Revoke an unclaimed enrollment invitation with fresh admin authentication."""
    _operator_origin_guard(request)
    _operator_csrf_guard(request, principal, x_csrf_token)
    if not operator_session_recently_mfa_verified(
        connection, session_id=principal.session_id, max_age_seconds=600,
    ):
        raise HTTPException(status_code=403, detail="Recent MFA verification is required")
    try:
        normalized = str(UUID(invitation_id))
        payload = await request.json()
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=400, detail="Invalid invitation revocation request") from None
    password = payload.get("password") if isinstance(payload, dict) else None
    password_row = find_operator_password_hash(connection, user_id=principal.user_id)
    if (
        not isinstance(password, str) or not password or len(password) > 1024
        or password_row is None or password_row[1] != "active"
        or not verify_operator_password(password_row[0], password)
    ):
        raise HTTPException(status_code=401, detail="Password re-authentication failed")
    with connection.transaction():
        target = revoke_operator_provisioning_invitation(
            connection, invitation_id=normalized, tenant_id=principal.tenant_id,
        )
        if target is None:
            raise HTTPException(status_code=409, detail="Invitation is unavailable or already claimed")
        insert_operator_audit_event(
            connection, tenant_id=principal.tenant_id, actor_user_id=principal.user_id,
            actor_kind="operator", action="auth.mfa.provisioning_invitation.revoked",
            remote_ip=_operator_client_ip(request), target_type="operator_user",
            target_id=target,
            metadata={"invitation_id": normalized, "severity": "high"},
        )
        enqueue_operator_security_notification(
            connection, notification_id=str(uuid4()), tenant_id=principal.tenant_id,
            recipient_user_id=target,
            event_type="mfa.provisioning_invitation.revoked",
            dedupe_key=f"provisioning-invitation-revoked:{normalized}",
            payload={"invitation_id": normalized},
        )
    return {"status": "revoked", "target_user_id": target}


@app.post("/operator/mfa/provisioning/claim")
async def operator_mfa_provisioning_claim(
    request: Request,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Exchange an invitation once for a narrowly scoped, ten-minute bearer context."""
    _operator_origin_guard(request)
    try:
        payload = await request.json()
        invitation_token = payload.get("invitation_token")
        if not isinstance(invitation_token, str):
            raise TypeError("missing invitation token")
        invitation_hash = hash_provisioning_token(invitation_token)
    except (ValueError, TypeError, AttributeError, UnicodeEncodeError):
        raise HTTPException(status_code=400, detail="Invalid or expired provisioning invitation") from None

    provisioning_token = generate_provisioning_token()
    with connection.transaction():
        invitation = consume_operator_provisioning_invitation(
            connection, token_hash=invitation_hash,
        )
        if invitation is None:
            raise HTTPException(status_code=400, detail="Invalid or expired provisioning invitation")
        invitation_id, tenant_id, user_id, email, role = invitation
        session_id = str(uuid4())
        created = create_operator_provisioning_session(
            connection, session_id=session_id, invitation_id=str(invitation_id),
            tenant_id=str(tenant_id), user_id=str(user_id),
            token_hash=hash_provisioning_token(provisioning_token),
            expires_at=datetime.now(UTC) + timedelta(minutes=10),
        )
        if not created:
            raise HTTPException(status_code=409, detail="Provisioning invitation could not be claimed")
        insert_operator_audit_event(
            connection, tenant_id=str(tenant_id), actor_user_id=None,
            actor_kind="system", action="auth.mfa.provisioning_invitation.claimed",
            remote_ip=_operator_client_ip(request), target_type="operator_user",
            target_id=str(user_id),
            metadata={"invitation_id": str(invitation_id), "severity": "high"},
        )
    return {
        "enrollment_token": provisioning_token,
        "expires_in_seconds": 600,
        "allowed_methods": ["webauthn", "totp"],
        "operator": {"email": str(email), "tenant_id": str(tenant_id), "role": str(role)},
        "restricted": True,
    }




@app.post("/operator/mfa/provisioning/passkey/options")
async def operator_mfa_provisioning_passkey_options(
    request: Request,
    context: tuple[str, str, str, str, str, str] = Depends(_operator_provisioning_context_dependency),
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Start a first-factor passkey ceremony bound to the restricted invitation session."""
    _operator_origin_guard(request)
    session_id, _invitation_id, tenant_id, user_id, email, _role = context
    origin, rp_id = _operator_webauthn_config(request)
    challenge = generate_webauthn_challenge()
    try:
        options_json = generate_registration_options_json(
            rp_id=rp_id,
            rp_name=os.environ.get("OPERATOR_WEBAUTHN_RP_NAME", "ISP RADIUS Operator"),
            user_id=UUID(user_id).bytes,
            user_name=email,
            user_display_name=email,
            challenge=challenge,
            exclude_credential_ids=list_active_operator_webauthn_credential_ids(
                connection, user_id=user_id,
            ),
        )
        options = json.loads(options_json)
        if not isinstance(options, dict) or not isinstance(options.get("challenge"), str):
            raise TypeError("Malformed registration options")
        if not hmac.compare_digest(
            hash_webauthn_challenge(_decode_webauthn_challenge(options["challenge"])),
            hash_webauthn_challenge(challenge),
        ):
            raise ValueError("Registration options challenge mismatch")
    except (ValueError, WebAuthnVerificationError, TypeError):
        raise HTTPException(status_code=503, detail="Unable to start passkey enrollment") from None

    with connection.transaction():
        create_operator_provisioning_webauthn_challenge(
            connection, challenge_id=str(uuid4()), session_id=session_id,
            tenant_id=tenant_id, user_id=user_id,
            challenge_hash=hash_webauthn_challenge(challenge), origin=origin, rp_id=rp_id,
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
        insert_operator_audit_event(
            connection, tenant_id=tenant_id, actor_user_id=user_id,
            actor_kind="operator", action="auth.mfa.first_factor_enrollment.started",
            remote_ip=_operator_client_ip(request),
            metadata={"method": "webauthn", "severity": "high"},
        )
    return {"publicKey": options, "allowed_methods": ["webauthn", "totp"], "restricted": True}


@app.post("/operator/mfa/provisioning/passkey/verify")
async def operator_mfa_provisioning_passkey_verify(
    request: Request,
    response: Response,
    context: tuple[str, str, str, str, str, str] = Depends(_operator_provisioning_context_dependency),
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Verify a first-factor passkey and exchange restricted access for a normal MFA session."""
    _operator_origin_guard(request)
    session_id, invitation_id, tenant_id, user_id, canonical_email, _role = context
    origin, rp_id = _operator_webauthn_config(request)
    raw_body = await request.body()
    if len(raw_body) > 16384:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        payload = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid passkey enrollment response") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("credential"), dict):
        raise HTTPException(status_code=400, detail="Invalid passkey enrollment response")
    challenge = _decode_webauthn_challenge(payload.get("challenge"))
    challenge_hash = hash_webauthn_challenge(challenge)
    pending = find_pending_operator_provisioning_webauthn_challenge(
        connection, challenge_hash=challenge_hash, session_id=session_id,
        tenant_id=tenant_id, user_id=user_id, origin=origin, rp_id=rp_id,
    )
    if pending is None:
        raise HTTPException(status_code=400, detail="Passkey enrollment challenge is invalid or expired")
    credential = payload["credential"]
    response_data = credential.get("response")
    if not isinstance(response_data, dict):
        raise HTTPException(status_code=400, detail="Invalid passkey enrollment response")
    transports = response_data.get("transports", credential.get("transports", []))
    allowed_transports = {"usb", "nfc", "ble", "smart-card", "hybrid", "internal"}
    if (
        not isinstance(transports, list) or len(transports) > 6
        or any(not isinstance(item, str) or item not in allowed_transports for item in transports)
    ):
        raise HTTPException(status_code=400, detail="Invalid authenticator transports")
    try:
        verified = verify_webauthn_registration(
            credential=credential, expected_challenge=challenge,
            expected_origin=origin, rp_id=rp_id, require_user_verification=True,
        )
    except (WebAuthnVerificationError, ValueError):
        with connection.transaction():
            record_operator_provisioning_webauthn_failure(
                connection, challenge_hash=challenge_hash, session_id=session_id,
            )
        raise HTTPException(status_code=400, detail="Passkey registration verification failed") from None

    tokens = issue_session_tokens()
    secure = _operator_cookie_secure()
    try:
        with connection.transaction():
            membership = find_operator_tenant_membership(
                connection, user_id=user_id, tenant_id=tenant_id,
            )
            if membership is None:
                raise HTTPException(status_code=403, detail="Operator membership is no longer eligible")
            canonical_email, current_role = membership
            if not consume_operator_provisioning_webauthn_challenge(
                connection, challenge_hash=challenge_hash, session_id=session_id,
                tenant_id=tenant_id, user_id=user_id, origin=origin, rp_id=rp_id,
            ):
                raise HTTPException(status_code=409, detail="Passkey challenge was already used")
            create_operator_webauthn_credential(
                connection, user_id=user_id, credential_id=verified.credential_id,
                public_key=verified.credential_public_key, sign_count=verified.sign_count,
                transports=transports, backup_eligible=verified.device_type == "multi_device",
                backup_state=verified.backed_up,
            )
            if not complete_operator_provisioning_session(
                connection, session_id=session_id, user_id=user_id,
            ):
                raise HTTPException(status_code=409, detail="Enrollment context expired or already consumed")
            revoke_operator_mfa_challenges(connection, user_id=user_id)
            normal_session_id = create_operator_session(
                connection, user_id=user_id, tenant_id=tenant_id,
                token_hash=tokens.session_hash, csrf_token_hash=tokens.csrf_hash,
                expires_at=tokens.expires_at, remote_ip=_operator_client_ip(request),
                user_agent=request.headers.get("user-agent"),
                mfa_verified_at=datetime.now(UTC),
            )
            insert_operator_audit_event(
                connection, tenant_id=tenant_id, actor_user_id=user_id,
                actor_kind="operator", action="auth.mfa.first_factor_enrollment.completed",
                remote_ip=_operator_client_ip(request), target_type="operator_session",
                target_id=normal_session_id,
                metadata={"method": "webauthn", "invitation_id": invitation_id, "severity": "high"},
            )
    except psycopg.IntegrityError:
        raise HTTPException(status_code=409, detail="This passkey is already registered") from None

    response.set_cookie(
        "operator_session", tokens.session_token, max_age=43200,
        httponly=True, secure=secure, samesite="lax", path="/",
    )
    response.set_cookie(
        "operator_csrf", tokens.csrf_token, max_age=43200,
        httponly=False, secure=secure, samesite="lax", path="/",
    )
    return {
        "status": "enrolled",
        "operator": {"email": canonical_email, "tenant_id": tenant_id, "role": current_role},
        "csrf_token": tokens.csrf_token,
        "expires_at": tokens.expires_at.isoformat(),
    }


@app.post("/operator/mfa/provisioning/totp/enroll")
async def operator_mfa_provisioning_totp_enroll(
    request: Request,
    context: tuple[str, str, str, str, str, str] = Depends(_operator_provisioning_context_dependency),
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Start TOTP enrollment using only the restricted first-factor context."""
    _operator_origin_guard(request)
    _, invitation_id, tenant_id, user_id, email, _ = context
    factor_id = str(uuid4())
    secret = generate_totp_secret()
    try:
        encrypted = encrypt_totp_secret(
            secret, user_id=user_id, factor_id=factor_id,
            key_provider=_operator_totp_key_provider(request),
        )
    except Exception:  # noqa: BLE001 - normalize KMS and cryptographic failures.
        raise HTTPException(status_code=503, detail="TOTP encryption service is unavailable") from None
    with connection.transaction():
        create_operator_totp_factor(
            connection, factor_id=factor_id, user_id=user_id,
            ciphertext=encrypted.ciphertext, nonce=encrypted.nonce,
            wrapped_data_key=encrypted.wrapped_data_key, key_version=encrypted.key_version,
            pending_expires_at=datetime.now(UTC) + timedelta(minutes=10),
        )
        insert_operator_audit_event(
            connection, tenant_id=tenant_id, actor_user_id=user_id,
            actor_kind="operator", action="auth.mfa.first_factor_enrollment.started",
            remote_ip=_operator_client_ip(request), target_type="operator_totp_factor",
            target_id=factor_id, metadata={"method": "totp", "invitation_id": invitation_id},
        )
    return {
        "factor_id": factor_id,
        "secret": secret,
        "provisioning_uri": totp_provisioning_uri(
            secret, account_name=email,
            issuer=os.environ.get("OPERATOR_TOTP_ISSUER", "ISP RADIUS"),
        ),
        "expires_in_seconds": 600,
        "restricted": True,
    }


@app.post("/operator/mfa/provisioning/totp/verify")
async def operator_mfa_provisioning_totp_verify(
    request: Request,
    response: Response,
    context: tuple[str, str, str, str, str, str] = Depends(_operator_provisioning_context_dependency),
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Activate the first factor and atomically exchange restricted access for a normal session."""
    _operator_origin_guard(request)
    secure = _operator_cookie_secure()
    session_id, invitation_id, tenant_id, user_id, _email, _ = context
    try:
        payload = await request.json()
        factor_id = str(UUID(payload.get("factor_id")))
        code = payload.get("code")
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=400, detail="Invalid first-factor verification") from None
    if not isinstance(code, str) or len(code) > 16:
        raise HTTPException(status_code=400, detail="Invalid TOTP code")
    factor = find_pending_operator_totp_factor(
        connection, factor_id=factor_id, user_id=user_id,
    )
    if factor is None:
        raise HTTPException(status_code=400, detail="TOTP enrollment is invalid or expired")
    try:
        secret = decrypt_totp_secret(
            EncryptedTOTPSecret(
                ciphertext=bytes(factor[2]), nonce=bytes(factor[3]),
                wrapped_data_key=bytes(factor[4]), key_version=str(factor[5]),
            ),
            user_id=user_id, factor_id=factor_id,
            key_provider=_operator_totp_key_provider(request),
        )
        accepted_step = verify_totp(secret, code)
    except Exception:  # noqa: BLE001 - normalize KMS and cryptographic failures.
        raise HTTPException(status_code=503, detail="TOTP verification service is unavailable") from None
    if accepted_step is None:
        with connection.transaction():
            record_operator_totp_enrollment_failure(
                connection, factor_id=factor_id, user_id=user_id,
            )
            insert_operator_audit_event(
                connection, tenant_id=tenant_id, actor_user_id=user_id,
                actor_kind="operator", action="auth.mfa.first_factor_enrollment.failed",
                remote_ip=_operator_client_ip(request), target_type="operator_totp_factor",
                target_id=factor_id, metadata={"method": "totp", "invitation_id": invitation_id},
            )
        raise HTTPException(status_code=401, detail="TOTP code is invalid")

    tokens = issue_session_tokens()
    with connection.transaction():
        membership = find_operator_tenant_membership(
            connection, user_id=user_id, tenant_id=tenant_id,
        )
        if membership is None:
            raise HTTPException(status_code=403, detail="Operator membership is no longer eligible")
        canonical_email, current_role = membership
        activated = activate_operator_totp_factor(
            connection, factor_id=factor_id, user_id=user_id, accepted_step=accepted_step,
        )
        if not activated or not complete_operator_provisioning_session(
            connection, session_id=session_id, user_id=user_id,
        ):
            raise HTTPException(status_code=409, detail="Enrollment context expired or already consumed")
        revoke_operator_mfa_challenges(connection, user_id=user_id)
        normal_session_id = create_operator_session(
            connection, user_id=user_id, tenant_id=tenant_id,
            token_hash=tokens.session_hash, csrf_token_hash=tokens.csrf_hash,
            expires_at=tokens.expires_at, remote_ip=_operator_client_ip(request),
            user_agent=request.headers.get("user-agent"),
            mfa_verified_at=datetime.now(UTC),
        )
        insert_operator_audit_event(
            connection, tenant_id=tenant_id, actor_user_id=user_id,
            actor_kind="operator", action="auth.mfa.first_factor_enrollment.completed",
            remote_ip=_operator_client_ip(request), target_type="operator_session",
            target_id=normal_session_id,
            metadata={"method": "totp", "invitation_id": invitation_id, "severity": "high"},
        )
    response.set_cookie(
        "operator_session", tokens.session_token, max_age=43200,
        httponly=True, secure=secure, samesite="lax", path="/",
    )
    response.set_cookie(
        "operator_csrf", tokens.csrf_token, max_age=43200,
        httponly=False, secure=secure, samesite="lax", path="/",
    )
    return {
        "status": "enrolled",
        "operator": {"email": canonical_email, "tenant_id": tenant_id, "role": current_role},
        "csrf_token": tokens.csrf_token,
        "expires_at": tokens.expires_at.isoformat(),
    }


@app.post("/operator/webauthn/register/options")
async def operator_webauthn_registration_options(
    request: Request,
    x_csrf_token: str | None = Header(default=None),
    principal: OperatorPrincipal = _operator_mfa_self_dependency,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Create a password-reauthenticated, user-bound passkey registration ceremony."""
    _operator_csrf_guard(request, principal, x_csrf_token)
    origin, rp_id = _operator_webauthn_config(request)
    raw_body = await request.body()
    if len(raw_body) > 4096:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        payload = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid enrollment request") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid enrollment request")
    password = payload.get("password")
    if not isinstance(password, str) or not password or len(password) > 1024:
        raise HTTPException(status_code=400, detail="Password re-authentication is required")

    password_row = find_operator_password_hash(connection, user_id=principal.user_id)
    if (
        password_row is None or password_row[1] != "active"
        or not verify_operator_password(password_row[0], password)
    ):
        raise HTTPException(status_code=401, detail="Password re-authentication failed")

    challenge = generate_webauthn_challenge()
    try:
        options_json = generate_registration_options_json(
            rp_id=rp_id,
            rp_name=os.environ.get("OPERATOR_WEBAUTHN_RP_NAME", "ISP RADIUS Operator"),
            user_id=UUID(principal.user_id).bytes,
            user_name=principal.email,
            user_display_name=principal.email,
            challenge=challenge,
            exclude_credential_ids=list_active_operator_webauthn_credential_ids(
                connection, user_id=principal.user_id,
            ),
        )
        options = json.loads(options_json)
        if not isinstance(options, dict) or not isinstance(options.get("challenge"), str):
            raise TypeError("Malformed registration options")
        if not hmac.compare_digest(
            hash_webauthn_challenge(_decode_webauthn_challenge(options["challenge"])),
            hash_webauthn_challenge(challenge),
        ):
            raise ValueError("Registration options challenge mismatch")
    except (ValueError, WebAuthnVerificationError, TypeError):
        raise HTTPException(status_code=503, detail="Unable to start passkey enrollment") from None

    challenge_hash = hash_webauthn_challenge(challenge)
    with connection.transaction():
        create_operator_mfa_challenge(
            connection,
            user_id=principal.user_id,
            challenge_hash=challenge_hash,
            method="webauthn",
            origin=origin,
            rp_id=rp_id,
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
        insert_operator_audit_event(
            connection, tenant_id=principal.tenant_id, actor_user_id=principal.user_id,
            actor_kind="operator", action="auth.webauthn.registration.started",
            remote_ip=_operator_client_ip(request), metadata={"method": "webauthn"},
        )
    return {"publicKey": options}


@app.post("/operator/webauthn/register/verify")
async def operator_webauthn_registration_verify(
    request: Request,
    x_csrf_token: str | None = Header(default=None),
    principal: OperatorPrincipal = _operator_mfa_self_dependency,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Verify attestation, then atomically consume its challenge and store public key."""
    _operator_csrf_guard(request, principal, x_csrf_token)
    origin, rp_id = _operator_webauthn_config(request)
    raw_body = await request.body()
    if len(raw_body) > 16384:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        payload = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid enrollment response") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("credential"), dict):
        raise HTTPException(status_code=400, detail="Invalid enrollment response")
    challenge = _decode_webauthn_challenge(payload.get("challenge"))
    challenge_hash = hash_webauthn_challenge(challenge)
    pending = find_pending_operator_mfa_challenge(
        connection, challenge_hash=challenge_hash, method="webauthn",
        origin=origin, rp_id=rp_id,
    )
    if pending is None or str(pending[1]) != principal.user_id:
        raise HTTPException(status_code=400, detail="Passkey enrollment challenge is invalid or expired")

    credential = payload["credential"]
    response_data = credential.get("response")
    if not isinstance(response_data, dict):
        raise HTTPException(status_code=400, detail="Invalid enrollment response")
    transports = response_data.get("transports", credential.get("transports", []))
    allowed_transports = {"usb", "nfc", "ble", "smart-card", "hybrid", "internal"}
    if (
        not isinstance(transports, list) or len(transports) > 6
        or any(not isinstance(item, str) or item not in allowed_transports for item in transports)
    ):
        raise HTTPException(status_code=400, detail="Invalid authenticator transports")

    try:
        verified = verify_webauthn_registration(
            credential=credential,
            expected_challenge=challenge,
            expected_origin=origin,
            rp_id=rp_id,
            require_user_verification=True,
        )
    except (WebAuthnVerificationError, ValueError):
        record_operator_mfa_challenge_failure(connection, challenge_hash=challenge_hash)
        raise HTTPException(status_code=400, detail="Passkey registration verification failed") from None

    try:
        with connection.transaction():
            consumed = consume_operator_mfa_challenge(
                connection, challenge_hash=challenge_hash, method="webauthn",
                origin=origin, rp_id=rp_id,
            )
            if consumed is None or str(consumed[1]) != principal.user_id:
                raise HTTPException(status_code=409, detail="Passkey enrollment challenge was already used")
            credential_row_id = create_operator_webauthn_credential(
                connection,
                user_id=principal.user_id,
                credential_id=verified.credential_id,
                public_key=verified.credential_public_key,
                sign_count=verified.sign_count,
                transports=transports,
                backup_eligible=verified.device_type == "multi_device",
                backup_state=verified.backed_up,
            )
            insert_operator_audit_event(
                connection, tenant_id=principal.tenant_id, actor_user_id=principal.user_id,
                actor_kind="operator", action="auth.webauthn.registration.succeeded",
                remote_ip=_operator_client_ip(request), target_type="webauthn_credential",
                target_id=credential_row_id,
                metadata={"method": "webauthn", "backup_eligible": verified.device_type == "multi_device"},
            )
    except psycopg.IntegrityError:
        raise HTTPException(status_code=409, detail="This passkey is already registered") from None

    return {"status": "registered", "credential_id": credential_row_id}


@app.get("/operator/session")
def operator_session(
    request: Request,
    principal: OperatorPrincipal = _operator_principal_dependency_injected,
) -> dict[str, object]:
    csrf_cookie = request.cookies.get("operator_csrf")
    if not csrf_cookie:
        raise HTTPException(status_code=401, detail="Operator CSRF cookie is missing")
    try:
        csrf_valid = hmac.compare_digest(
            hash_token(csrf_cookie), principal.csrf_token_hash
        )
    except ValueError:
        csrf_valid = False
    if not csrf_valid:
        raise HTTPException(status_code=401, detail="Operator CSRF cookie is invalid")
    return {
        "operator": {
            "user_id": principal.user_id,
            "email": principal.email,
            "tenant_id": principal.tenant_id,
            "role": principal.role,
        },
        "permissions": sorted(permissions_for_role(principal.role)),
        "csrf_token": csrf_cookie,
    }


@app.post("/operator/logout", status_code=status.HTTP_204_NO_CONTENT)
def operator_logout(
    request: Request,
    response: Response,
    x_csrf_token: str | None = Header(default=None),
    principal: OperatorPrincipal = _operator_principal_dependency_injected,
    connection: psycopg.Connection = _database_dependency,
) -> Response:
    _operator_origin_guard(request)
    csrf_cookie = request.cookies.get("operator_csrf")
    if not csrf_matches(
        supplied_header=x_csrf_token,
        csrf_cookie=csrf_cookie,
        stored_hash=principal.csrf_token_hash,
    ):
        raise HTTPException(status_code=403, detail="CSRF validation failed")
    session_token = request.cookies.get("operator_session", "")
    with connection.transaction():
        revoked = revoke_operator_session(
            connection, token_hash=hash_token(session_token)
        )
        if revoked is not None:
            insert_operator_audit_event(
                connection,
                tenant_id=principal.tenant_id,
                actor_user_id=principal.user_id,
                actor_kind="operator",
                action="auth.logout",
                remote_ip=_operator_client_ip(request),
                target_type="operator_session",
                target_id=str(revoked[0]),
            )
    secure = _operator_cookie_secure()
    response.delete_cookie("operator_session", path="/", secure=secure, httponly=True, samesite="lax")
    response.delete_cookie("operator_csrf", path="/", secure=secure, httponly=False, samesite="lax")
    response.status_code = status.HTTP_204_NO_CONTENT
    return response




@app.get("/operator/notifications/dashboard")
def operator_notification_dashboard(
    principal: OperatorPrincipal = _operator_notifications_read_dependency,
    window_hours: int = Query(default=24, ge=1, le=168),
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Return tenant-scoped notification queue health for the admin console."""
    if not operator_session_recently_mfa_verified(
        connection, session_id=principal.session_id, max_age_seconds=600,
    ):
        raise HTTPException(status_code=403, detail="Recent MFA verification is required")
    metrics = get_operator_notification_dashboard(
        connection, tenant_id=principal.tenant_id, window_hours=window_hours,
    )
    return metrics


@app.get("/operator/notifications/dead-letter")
def operator_notification_dead_letters(
    principal: OperatorPrincipal = _operator_notifications_read_dependency,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1000000),
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """List dead-letter notifications within the authenticated tenant."""
    if not operator_session_recently_mfa_verified(
        connection, session_id=principal.session_id, max_age_seconds=600,
    ):
        raise HTTPException(status_code=403, detail="Recent MFA verification is required")
    rows = list_operator_notification_dead_letters(
        connection, tenant_id=principal.tenant_id, limit=limit, offset=offset,
    )
    return {
        "items": [
            {
                "id": str(row[0]),
                "event_type": row[1],
                "recipient_email": row[2],
                "attempts": int(row[3]),
                "last_error_code": row[4],
                "created_at": row[5].isoformat(),
                "replay_count": int(row[6]),
                "last_replayed_at": row[7].isoformat() if row[7] else None,
            }
            for row in rows
        ],
        "limit": limit,
        "offset": offset,
    }


@app.post("/operator/notifications/{notification_id}/replay")
async def operator_notification_replay(
    notification_id: str,
    request: Request,
    x_csrf_token: str | None = Header(default=None),
    principal: OperatorPrincipal = _operator_notifications_replay_dependency,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Replay one dead-letter notification after fresh MFA and password checks."""
    _operator_origin_guard(request)
    _operator_csrf_guard(request, principal, x_csrf_token)
    if not operator_session_recently_mfa_verified(
        connection, session_id=principal.session_id, max_age_seconds=600,
    ):
        raise HTTPException(status_code=403, detail="Recent MFA verification is required")
    try:
        normalized_id = str(UUID(notification_id))
        payload = await request.json()
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=400, detail="Invalid notification replay request") from None
    password = payload.get("password") if isinstance(payload, dict) else None
    password_row = find_operator_password_hash(connection, user_id=principal.user_id)
    if (
        not isinstance(password, str) or not password or len(password) > 1024
        or password_row is None or password_row[1] != "active"
        or not verify_operator_password(password_row[0], password)
    ):
        raise HTTPException(status_code=401, detail="Password re-authentication failed")
    with connection.transaction():
        replay_count = replay_operator_security_notification(
            connection, notification_id=normalized_id,
            tenant_id=principal.tenant_id, actor_user_id=principal.user_id,
        )
        if replay_count is None:
            raise HTTPException(
                status_code=409,
                detail="Notification is not replayable or its replay limit was reached",
            )
        insert_operator_audit_event(
            connection, tenant_id=principal.tenant_id, actor_user_id=principal.user_id,
            actor_kind="operator", action="notification.dead_letter.replayed",
            remote_ip=_operator_client_ip(request), target_type="security_notification",
            target_id=normalized_id,
            metadata={"replay_count": replay_count, "severity": "high"},
        )
    return {"status": "requeued", "notification_id": normalized_id, "replay_count": replay_count}


@app.get("/operator/subscribers")
def operator_subscriber_directory(
    principal: OperatorPrincipal = _operator_subscribers_read_dependency,
    status_filter: str | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Return a read-only subscriber directory for the authenticated tenant."""
    try:
        return list_subscriber_directory(
            connection,
            tenant_id=principal.tenant_id,
            status=status_filter,
            search=search,
            limit=limit,
            offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc



@app.get("/operator/subscribers/{subscriber_id}")
def operator_subscriber_detail(
    subscriber_id: str,
    principal: OperatorPrincipal = _operator_subscribers_read_dependency,
    event_limit: int = Query(default=20, ge=1, le=50),
    event_offset: int = Query(default=0, ge=0, le=100_000),
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Return tenant-scoped subscriber and plan details with safe audit history."""
    try:
        detail = get_subscriber_detail(
            connection, tenant_id=principal.tenant_id, subscriber_id=subscriber_id,
            event_limit=event_limit, event_offset=event_offset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if detail is None:
        raise HTTPException(status_code=404, detail="Subscriber not found")
    return detail


@app.get("/operator/subscribers/{subscriber_id}/billing-history")
def operator_subscriber_billing_history(
    subscriber_id: str,
    principal: OperatorPrincipal = _operator_billing_read_dependency,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Return read-only billing events for a subscriber in the session tenant."""
    try:
        history = list_subscriber_billing_history(
            connection, tenant_id=principal.tenant_id, subscriber_id=subscriber_id,
            limit=limit, offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if history is None:
        raise HTTPException(status_code=404, detail="Subscriber not found")
    return history


@app.get("/operator/monitoring/sessions")
def operator_monitoring_sessions(
    principal: OperatorPrincipal = _operator_sessions_read_dependency,
    state: str | None = Query(default=None),
    search: str | None = Query(default=None, max_length=128),
    nas_identifier: str | None = Query(default=None, max_length=253),
    stale_after_seconds: int = Query(default=300, ge=30, le=86400),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """Browser-safe, read-only monitoring BFF scoped to the operator session."""
    try:
        items = list_subscriber_sessions(
            connection,
            tenant_id=principal.tenant_id,
            state=state,
            search=search,
            nas_identifier=nas_identifier,
            stale_after_seconds=stale_after_seconds,
            limit=limit,
            offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"items": items, "limit": limit, "offset": offset}


@app.get("/operator/monitoring/sessions/summary")
def operator_monitoring_session_summary(
    principal: OperatorPrincipal = _operator_sessions_read_dependency,
    stale_after_seconds: int = Query(default=300, ge=30, le=86400),
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, int]:
    """Return monitoring summary for the tenant bound to the operator session."""
    try:
        return get_subscriber_session_summary(
            connection,
            tenant_id=principal.tenant_id,
            stale_after_seconds=stale_after_seconds,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/health/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready")
def ready(connection: psycopg.Connection = _database_dependency) -> dict[str, str]:
    connection.execute("SELECT 1")
    return {"status": "ready"}


@app.get("/radius/capabilities")
def radius_capabilities(response: Response) -> dict[str, object]:
    """Return static, versioned protocol capability metadata without database access."""
    response.headers["Cache-Control"] = "public, max-age=300"
    return get_protocol_capabilities()


@app.post("/radius/authenticate", status_code=status.HTTP_204_NO_CONTENT)
async def radius_authenticate(
    request: Request,
    connection: psycopg.Connection = _database_dependency,
) -> Response:
    """Validate one PAP credential request sent over the protected REST channel."""
    raw_body = await request.body()
    if len(raw_body) > 8192:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        form = parse_qs(raw_body.decode("utf-8"), keep_blank_values=True, strict_parsing=True)
        username = form["username"][0]
        password = form["password"][0]
        nas_ip = form["nas_ip"][0]
        if any(len(form[key]) != 1 for key in ("username", "password", "nas_ip")):
            raise ValueError("duplicate form field")
    except (UnicodeDecodeError, KeyError, IndexError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid authentication request") from None

    remote_ip = _operator_client_ip(request)
    _enforce_api_rate_limit(
        connection, bucket="radius-auth-source", identifier=remote_ip,
        limit=600, window_seconds=60,
    )
    _enforce_api_rate_limit(
        connection, bucket="radius-auth-identity", identifier=f"{remote_ip}:{username}",
        limit=10, window_seconds=300,
    )
    subscriber = await run_in_threadpool(
        DEFAULT_AUTHENTICATION_DISPATCHER.authenticate,
        AuthenticationMethod.PAP,
        connection,
        nas_ip=nas_ip,
        username=username,
        credentials={"password": password},
    )
    if subscriber is None:
        raise HTTPException(status_code=401, detail="Invalid subscriber credentials")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post("/radius/authorize")
async def radius_authorize(
    request: Request,
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, dict[str, str]]:
    """Return validated Access-Accept reply attributes for an active subscriber."""
    raw_body = await request.body()
    if len(raw_body) > 4096:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        form = parse_qs(raw_body.decode("utf-8"), keep_blank_values=True, strict_parsing=True)
        username = form["username"][0]
        nas_ip = form["nas_ip"][0]
        if any(len(form[key]) != 1 for key in ("username", "nas_ip")):
            raise ValueError("duplicate form field")
    except (UnicodeDecodeError, KeyError, IndexError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid authorization request") from None

    remote_ip = _operator_client_ip(request)
    _enforce_api_rate_limit(
        connection, bucket="radius-authorize-source", identifier=remote_ip,
        limit=1200, window_seconds=60,
    )
    _enforce_api_rate_limit(
        connection, bucket="radius-authorize-identity", identifier=f"{remote_ip}:{username}",
        limit=60, window_seconds=60,
    )
    try:
        authorization = await run_in_threadpool(
            authorize_subscriber, connection, nas_ip=nas_ip, username=username,
        )
    except NotImplementedError as exc:
        raise HTTPException(status_code=503, detail="NAS RADIUS profile is unsupported") from exc
    if authorization is None:
        raise HTTPException(status_code=401, detail="Subscriber authorization rejected")
    return {
        attribute: {"op": ":=", "value": value}
        for attribute, value in authorization.attributes.items()
    }


_ACCOUNTING_FORM_FIELDS = {
    "acct_status_type": "Acct-Status-Type",
    "acct_session_id": "Acct-Session-Id",
    "username": "User-Name",
    "event_timestamp": "Event-Timestamp",
    "acct_delay_time": "Acct-Delay-Time",
    "acct_input_octets": "Acct-Input-Octets",
    "acct_input_gigawords": "Acct-Input-Gigawords",
    "acct_output_octets": "Acct-Output-Octets",
    "acct_output_gigawords": "Acct-Output-Gigawords",
    "acct_session_time": "Acct-Session-Time",
    "acct_terminate_cause": "Acct-Terminate-Cause",
}


@app.post("/radius/accounting", status_code=status.HTTP_204_NO_CONTENT)
async def radius_accounting(
    request: Request,
    connection: psycopg.Connection = _database_dependency,
) -> Response:
    """Atomically accept, deduplicate, project and meter a FreeRADIUS accounting event."""
    raw_body = await request.body()
    if len(raw_body) > 8192:
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        form = parse_qs(raw_body.decode("utf-8"), keep_blank_values=True, strict_parsing=True)
        if any(len(values) != 1 for values in form.values()):
            raise ValueError("duplicate form field")
        nas_ip = str(ip_address(form["nas_ip"][0]))
        attributes = {
            radius_name: form[field_name][0]
            for field_name, radius_name in _ACCOUNTING_FORM_FIELDS.items()
            if field_name in form and form[field_name][0] != ""
        }
        if not attributes.get("Acct-Session-Id") or not attributes.get("User-Name"):
            raise ValueError("required accounting fields are missing")
        if not attributes.get("Acct-Status-Type"):
            raise ValueError("Acct-Status-Type is required")
    except (UnicodeDecodeError, KeyError, IndexError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid accounting request") from None

    _enforce_api_rate_limit(
        connection, bucket="radius-accounting-source", identifier=_operator_client_ip(request),
        limit=12000, window_seconds=60,
    )
    try:
        with connection.transaction():
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    SELECT tenant_id, name
                      FROM nas_devices
                     WHERE address = %s AND enabled = TRUE
                    """,
                    (nas_ip,),
                )
                nas_rows = cursor.fetchall()
            finally:
                cursor.close()

            if len(nas_rows) != 1:
                raise HTTPException(status_code=401, detail="Unknown or ambiguous NAS source")

            tenant_id, nas_name = nas_rows[0]
            attributes["NAS-Identifier"] = str(nas_name)
            event = normalize_accounting(attributes)
            await run_in_threadpool(
                record_accounting_event_with_usage,
                connection,
                tenant_id=str(tenant_id),
                event=event,
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid accounting attributes") from exc

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.get("/monitoring/sessions")
def monitoring_sessions(
    tenant_id: str = Depends(_monitoring_tenant_dependency),
    state: str | None = Query(default=None),
    search: str | None = Query(default=None, max_length=128),
    nas_identifier: str | None = Query(default=None, max_length=253),
    stale_after_seconds: int = Query(default=300, ge=30, le=86400),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, object]:
    """List sessions for the authenticated tenant."""
    try:
        items = list_subscriber_sessions(
            connection, tenant_id=tenant_id, state=state, search=search,
            nas_identifier=nas_identifier, stale_after_seconds=stale_after_seconds,
            limit=limit, offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"items": items, "limit": limit, "offset": offset}


@app.get("/monitoring/sessions/summary")
def monitoring_session_summary(
    tenant_id: str = Depends(_monitoring_tenant_dependency),
    stale_after_seconds: int = Query(default=300, ge=30, le=86400),
    connection: psycopg.Connection = _database_dependency,
) -> dict[str, int]:
    """Return tenant-scoped session counts and usage counters."""
    try:
        return get_subscriber_session_summary(
            connection, tenant_id=tenant_id, stale_after_seconds=stale_after_seconds,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# Subscriber contact PII uses a dedicated KMS context and masked operator responses.
app.include_router(
    create_subscriber_contact_router(
        database_dependency=_database_connection,
        require_permission=require_operator_permission,
        csrf_guard=_operator_csrf_guard,
        origin_guard=_operator_origin_guard,
    )
)

app.include_router(
    create_subscriber_contact_verification_router(
        database_dependency=_database_connection,
        require_permission=require_operator_permission,
        csrf_guard=_operator_csrf_guard,
        origin_guard=_operator_origin_guard,
    )
)



# Subscriber portal authentication is isolated from operator cookies and sessions.
app.include_router(
    create_subscriber_portal_auth_router(
        database_dependency=_database_connection,
        origin_guard=_subscriber_portal_origin_guard,
    )
)


# Subscriber document APIs require the separate subscriber cookie and database session.
_subscriber_portal_session_dependency = create_subscriber_portal_session_dependency(
    _database_connection,
)
app.include_router(
    create_subscriber_portal_document_router(
        database_dependency=_database_connection,
        session_dependency=_subscriber_portal_session_dependency,
    )
)


# Invoice routes reuse the established operator session, RBAC and CSRF guards.
app.include_router(
    create_invoice_router(
        database_dependency=_database_connection,
        require_permission=require_operator_permission,
        csrf_guard=_operator_csrf_guard,
        origin_guard=_operator_origin_guard,
    )
)


# Payment intake routes use the existing operator guards and a server-owned gateway registry.
app.include_router(
    create_payment_router(
        database_dependency=_database_connection,
        require_permission=require_operator_permission,
        csrf_guard=_operator_csrf_guard,
        origin_guard=_operator_origin_guard,
        gateway_factory_registry=payment_gateway_adapter_factories,
    )
)


# SSLCommerz uses its documented form IPN and mandatory Order Validation API, not generic HMAC webhooks.
app.include_router(
    create_sslcommerz_webhook_router(
        database_dependency=_database_connection,
        require_permission=require_operator_permission,
        csrf_guard=_operator_csrf_guard,
        origin_guard=_operator_origin_guard,
    )
)

# Stripe uses signed raw-body webhooks and provider-object settlement reconciliation.
app.include_router(
    create_stripe_router(
        database_dependency=_database_connection,
        require_permission=require_operator_permission,
        csrf_guard=_operator_csrf_guard,
        origin_guard=_operator_origin_guard,
    )
)

# bKash browser returns are signals only; settlement requires Execute/Query reconciliation.
app.include_router(
    create_bkash_router(
        database_dependency=_database_connection,
        require_permission=require_operator_permission,
        csrf_guard=_operator_csrf_guard,
        origin_guard=_operator_origin_guard,
    )
)


# Tenant-scoped gateway credential lifecycle uses dedicated RBAC and KMS encryption.
app.include_router(
    create_payment_gateway_account_router(
        database_dependency=_database_connection,
        require_permission=require_operator_permission,
        csrf_guard=_operator_csrf_guard,
        origin_guard=_operator_origin_guard,
    )
)


# Payment allocation routes reuse the same operator session, tenant and audit controls.
app.include_router(
    create_allocation_router(
        database_dependency=_database_connection,
        require_permission=require_operator_permission,
        csrf_guard=_operator_csrf_guard,
        origin_guard=_operator_origin_guard,
    )
)


# Refund recording uses the same tenant-bound operator, CSRF and audit controls.
app.include_router(
    create_refund_router(
        database_dependency=_database_connection,
        require_permission=require_operator_permission,
        csrf_guard=_operator_csrf_guard,
        origin_guard=_operator_origin_guard,
    )
)

# Credit notes use the same tenant-bound operator session, billing RBAC and CSRF guards.
app.include_router(
    create_credit_note_router(
        database_dependency=_database_connection,
        require_permission=require_operator_permission,
        csrf_guard=_operator_csrf_guard,
        origin_guard=_operator_origin_guard,
    )
)

# Debit notes use the same tenant-bound invoice and billing operator controls.
app.include_router(
    create_debit_note_router(
        database_dependency=_database_connection,
        require_permission=require_operator_permission,
        csrf_guard=_operator_csrf_guard,
        origin_guard=_operator_origin_guard,
    )
)

# Receipt issue and reprint routes use the existing billing operator controls.
app.include_router(
    create_receipt_router(
        database_dependency=_database_connection,
        require_permission=require_operator_permission,
        csrf_guard=_operator_csrf_guard,
        origin_guard=_operator_origin_guard,
    )
)

# Bank statement import, matching and close use the same billing operator controls.
app.include_router(
    create_reconciliation_router(
        database_dependency=_database_connection,
        require_permission=require_operator_permission,
        csrf_guard=_operator_csrf_guard,
        origin_guard=_operator_origin_guard,
    )
)

app.include_router(
    create_accounting_reports_router(
        database_dependency=_database_connection,
        require_permission=require_operator_permission,
    )
)

app.include_router(
    create_accounting_configuration_router(
        database_dependency=_database_connection,
        require_permission=require_operator_permission,
        csrf_guard=_operator_csrf_guard,
        origin_guard=_operator_origin_guard,
    )
)

# Fiscal-period close and trial-balance reporting use billing operator controls.
app.include_router(
    create_fiscal_period_router(
        database_dependency=_database_connection,
        require_permission=require_operator_permission,
        csrf_guard=_operator_csrf_guard,
        origin_guard=_operator_origin_guard,
    )
)


# Scheduled accounting reports reuse the authenticated tenant and CSRF controls.
app.include_router(
    create_accounting_report_schedule_router(
        database_dependency=_database_connection,
        require_permission=require_operator_permission,
        csrf_guard=_operator_csrf_guard,
        origin_guard=_operator_origin_guard,
    )
)
