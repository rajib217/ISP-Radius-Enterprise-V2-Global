"""Tenant-scoped manual and verified-gateway payment intake.

Confirmed receipts are posted to settlement assets and customer-credit liabilities.
Invoice allocation is a separate workflow and is deliberately not implemented here.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from uuid import UUID, uuid4

import psycopg

from isp_radius.billing.gateways import VerifiedGatewayEvent

_MONEY = Decimal("0.0001")
_CHANNELS = {"cash", "bank_transfer", "mobile_financial_service"}


def _money(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
        raise ValueError("payment amount must be a finite positive Decimal")
    if value >= Decimal(1000000000000000):
        raise ValueError("payment amount exceeds NUMERIC(19,4) capacity")
    try:
        result = value.quantize(_MONEY, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError("payment amount exceeds NUMERIC(19,4) capacity") from exc
    if result <= 0:
        raise ValueError("payment amount must remain positive at four-decimal precision")
    return result


def _currency(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Z]{3}", value):
        raise ValueError("currency must be three uppercase letters")
    return value


def _aware(value: datetime, field: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")
    return value


def _digest(payload: dict[str, object]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _allocate_payment_number(
    connection: psycopg.Connection, *, tenant_id: str, confirmed_at: datetime
) -> str:
    year = confirmed_at.year
    if year < 2000:
        raise ValueError("payment confirmation year must be 2000 or later")
    next_value = connection.execute(
        """
        INSERT INTO payment_number_counters (tenant_id, numbering_year, next_value)
        VALUES (%s, %s, 2)
        ON CONFLICT (tenant_id, numbering_year)
        DO UPDATE SET next_value = payment_number_counters.next_value + 1
        RETURNING next_value - 1
        """,
        (tenant_id, year),
    ).fetchone()[0]
    return f"PAY-{year}-{next_value:06d}"


def _post_confirmed_payment(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    subscriber_id: str,
    amount: Decimal,
    currency: str,
    channel: str,
    source_kind: str,
    provider: str | None,
    gateway_account_key: str | None,
    external_transaction_id: str | None,
    reference: str,
    reason: str,
    payer_name: str | None,
    received_at: datetime,
    confirmed_at: datetime,
    idempotency_key: str,
    request_digest: str,
    created_by: str | None,
    payment_intent_id: str | None,
) -> dict[str, object]:
    profile = connection.execute(
        """
        SELECT settlement.id, settlement.account_type, settlement.is_active,
               credit.id, credit.account_type, credit.is_active
          FROM payment_posting_profiles profile
          JOIN chart_of_accounts settlement
            ON settlement.tenant_id = profile.tenant_id
           AND settlement.id = profile.settlement_account_id
           AND settlement.currency = profile.currency
          JOIN chart_of_accounts credit
            ON credit.tenant_id = profile.tenant_id
           AND credit.id = profile.customer_credit_account_id
           AND credit.currency = profile.currency
         WHERE profile.tenant_id = %s AND profile.currency = %s
           AND profile.channel = %s
        """,
        (tenant_id, currency, channel),
    ).fetchone()
    if profile is None:
        raise ValueError("configure a payment posting profile before confirming payments")
    if profile[1] != "asset" or not profile[2]:
        raise ValueError("payment settlement account must be an active asset account")
    if profile[4] != "liability" or not profile[5]:
        raise ValueError("customer credit account must be an active liability account")

    payment_number = _allocate_payment_number(
        connection, tenant_id=tenant_id, confirmed_at=confirmed_at
    )
    journal_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO journal_entries (
            id, tenant_id, reference, description, effective_at, status
        ) VALUES (%s, %s, %s, %s, %s, 'draft')
        """,
        (
            journal_id, tenant_id, payment_number,
            f"Payment {payment_number} received for subscriber {subscriber_id}",
            received_at,
        ),
    )
    for line_number, (account_id, side) in enumerate(
        ((profile[0], "debit"), (profile[3], "credit")), start=1
    ):
        connection.execute(
            """
            INSERT INTO journal_lines (
                id, tenant_id, journal_entry_id, account_id,
                line_number, side, amount, currency, memo
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                str(uuid4()), tenant_id, journal_id, account_id,
                line_number, side, amount, currency, "Payment intake posting",
            ),
        )
    connection.execute(
        "UPDATE journal_entries SET status = 'posted' WHERE tenant_id = %s AND id = %s",
        (tenant_id, journal_id),
    )
    payment_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO payments (
            id, tenant_id, subscriber_id, payment_number, amount, currency,
            channel, source_kind, provider, gateway_account_key, external_transaction_id,
            reference, reason, payer_name, received_at, confirmed_at,
            idempotency_key, request_digest, created_by, payment_intent_id,
            journal_entry_id
        ) VALUES (
            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
        )
        """,
        (
            payment_id, tenant_id, subscriber_id, payment_number, amount, currency,
            channel, source_kind, provider, gateway_account_key, external_transaction_id,
            reference, reason, payer_name, received_at, confirmed_at,
            idempotency_key, request_digest, created_by, payment_intent_id, journal_id,
        ),
    )
    return get_payment(connection, tenant_id=tenant_id, payment_id=payment_id)


def record_manual_payment(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    subscriber_id: str,
    created_by: str,
    idempotency_key: str,
    amount: Decimal,
    currency: str,
    channel: str,
    reference: str,
    reason: str,
    received_at: datetime,
    payer_name: str | None = None,
) -> dict[str, object]:
    """Record a payment already received by an authorized operator."""
    tenant_id, subscriber_id, created_by = (
        str(UUID(tenant_id)), str(UUID(subscriber_id)), str(UUID(created_by))
    )
    amount, currency = _money(amount), _currency(currency)
    received_at = _aware(received_at, "received_at")
    now = datetime.now(UTC)
    if received_at > now + timedelta(minutes=5):
        raise ValueError("received_at cannot be in the future")
    if channel not in _CHANNELS:
        raise ValueError("unsupported manual payment channel")
    if not isinstance(reference, str) or not 1 <= len(reference.strip()) <= 160:
        raise ValueError("payment reference is required")
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
        raise ValueError("payment reason must contain 3 to 500 characters")
    if payer_name is not None and len(payer_name) > 160:
        raise ValueError("payer name is too long")
    if not isinstance(idempotency_key, str) or not 8 <= len(idempotency_key) <= 128:
        raise ValueError("idempotency_key must contain 8 to 128 characters")

    payload = {
        "tenant_id": tenant_id, "subscriber_id": subscriber_id, "created_by": created_by,
        "amount": str(amount), "currency": currency, "channel": channel,
        "reference": reference.strip(), "reason": reason.strip(),
        "received_at": received_at.isoformat(), "payer_name": payer_name,
    }
    digest = _digest(payload)
    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"manual-payment:{tenant_id}:{idempotency_key}",),
    )
    existing = connection.execute(
        """
        SELECT id, request_digest FROM payments
         WHERE tenant_id = %s AND idempotency_key = %s
        """,
        (tenant_id, idempotency_key),
    ).fetchone()
    if existing is not None:
        if existing[1] != digest:
            raise ValueError("idempotency_key was already used for a different payment")
        return get_payment(connection, tenant_id=tenant_id, payment_id=str(existing[0]))

    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"manual-reference:{tenant_id}:{channel}:{reference.strip()}",),
    )
    reference_exists = connection.execute(
        """
        SELECT 1 FROM payments
         WHERE tenant_id = %s AND channel = %s AND reference = %s
           AND source_kind = 'manual'
        """,
        (tenant_id, channel, reference.strip()),
    ).fetchone()
    if reference_exists is not None:
        raise ValueError("manual payment reference has already been recorded")

    if connection.execute(
        "SELECT 1 FROM subscribers WHERE tenant_id = %s AND id = %s",
        (tenant_id, subscriber_id),
    ).fetchone() is None:
        raise LookupError("subscriber not found in the active tenant")
    return _post_confirmed_payment(
        connection,
        tenant_id=tenant_id,
        subscriber_id=subscriber_id,
        amount=amount,
        currency=currency,
        channel=channel,
        source_kind="manual",
        provider=None,
        gateway_account_key=None,
        external_transaction_id=None,
        reference=reference.strip(),
        reason=reason.strip(),
        payer_name=payer_name.strip() if payer_name else None,
        received_at=received_at,
        confirmed_at=now,
        idempotency_key=idempotency_key,
        request_digest=digest,
        created_by=created_by,
        payment_intent_id=None,
    )


def create_payment_intent(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    subscriber_id: str,
    created_by: str,
    idempotency_key: str,
    provider: str,
    gateway_account_key: str,
    provider_order_reference: str,
    amount: Decimal,
    currency: str,
    expires_at: datetime,
) -> dict[str, object]:
    """Create a server-owned, amount-bound gateway order reference."""
    tenant_id, subscriber_id, created_by = (
        str(UUID(tenant_id)), str(UUID(subscriber_id)), str(UUID(created_by))
    )
    amount, currency = _money(amount), _currency(currency)
    expires_at = _aware(expires_at, "expires_at")
    now = datetime.now(UTC)
    if not isinstance(provider, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,63}", provider):
        raise ValueError("provider key must be a lowercase provider slug")
    if provider == "sslcommerz" and (
        currency != "BDT"
        or amount < Decimal("10.00")
        or amount > Decimal("500000.00")
        or amount != amount.quantize(Decimal("0.01"))
    ):
        raise ValueError("SSLCommerz intents require a BDT amount from 10.00 to 500000.00 with two decimals or fewer")
    if not isinstance(gateway_account_key, str) or not re.fullmatch(
        r"[a-z0-9][a-z0-9_-]{7,63}", gateway_account_key
    ):
        raise ValueError("gateway account key is invalid")
    account = connection.execute(
        """
        SELECT 1 FROM payment_gateway_accounts
         WHERE tenant_id = %s AND provider = %s AND account_key = %s
           AND status = 'active'
        """,
        (tenant_id, provider, gateway_account_key),
    ).fetchone()
    if account is None:
        raise ValueError("payment gateway account is not active for this tenant")
    if not isinstance(provider_order_reference, str):
        raise TypeError("provider order reference must be a string")
    provider_order_reference = provider_order_reference.strip()
    if not 1 <= len(provider_order_reference) <= 128:
        raise ValueError("provider order reference is required")
    if provider == "sslcommerz" and (
        len(provider_order_reference) > 30
        or not re.fullmatch(r"[A-Za-z0-9_-]+", provider_order_reference)
    ):
        raise ValueError("SSLCommerz order reference must be 1 to 30 alphanumeric characters, hyphens or underscores")
    if not now < expires_at <= now + timedelta(days=7):
        raise ValueError("payment intent expiry must be within the next seven days")
    if not isinstance(idempotency_key, str) or not 8 <= len(idempotency_key) <= 128:
        raise ValueError("idempotency_key must contain 8 to 128 characters")
    payload = {
        "tenant_id": tenant_id, "subscriber_id": subscriber_id, "created_by": created_by,
        "provider": provider, "gateway_account_key": gateway_account_key,
        "provider_order_reference": provider_order_reference,
        "amount": str(amount), "currency": currency, "expires_at": expires_at.isoformat(),
    }
    digest = _digest(payload)
    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"payment-intent:{tenant_id}:{idempotency_key}",),
    )
    existing = connection.execute(
        """
        SELECT id, request_digest FROM payment_intents
         WHERE tenant_id = %s AND idempotency_key = %s
        """,
        (tenant_id, idempotency_key),
    ).fetchone()
    if existing is not None:
        if existing[1] != digest:
            raise ValueError("idempotency_key was already used for a different payment intent")
        return get_payment_intent(
            connection, tenant_id=tenant_id, intent_id=str(existing[0])
        )
    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"payment-order:{tenant_id}:{provider}:{gateway_account_key}:{provider_order_reference}",),
    )
    order_exists = connection.execute(
        """
        SELECT 1 FROM payment_intents
         WHERE tenant_id = %s AND provider = %s AND gateway_account_key = %s
           AND provider_order_reference = %s
        """,
        (tenant_id, provider, gateway_account_key, provider_order_reference),
    ).fetchone()
    if order_exists is not None:
        raise ValueError("provider order reference has already been registered")
    if connection.execute(
        "SELECT 1 FROM subscribers WHERE tenant_id = %s AND id = %s",
        (tenant_id, subscriber_id),
    ).fetchone() is None:
        raise LookupError("subscriber not found in the active tenant")
    intent_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO payment_intents (
            id, tenant_id, subscriber_id, provider, gateway_account_key,
            provider_order_reference, amount, currency, expires_at,
            idempotency_key, request_digest, created_by
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            intent_id, tenant_id, subscriber_id, provider, gateway_account_key,
            provider_order_reference, amount, currency, expires_at,
            idempotency_key, digest, created_by,
        ),
    )
    return get_payment_intent(connection, tenant_id=tenant_id, intent_id=intent_id)


def _insert_gateway_event(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    provider: str,
    gateway_account_key: str,
    event: VerifiedGatewayEvent,
    outcome: str,
    intent_id: str | None = None,
    payment_id: str | None = None,
) -> None:
    connection.execute(
        """
        INSERT INTO payment_gateway_events (
            id, tenant_id, provider, gateway_account_key, provider_event_id,
            payload_digest, event_type, outcome, payment_intent_id, payment_id
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            str(uuid4()), tenant_id, provider, gateway_account_key,
            event.event_id, event.payload_digest, event.status, outcome, intent_id, payment_id,
        ),
    )


def record_gateway_risk_review(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    provider: str,
    gateway_account_key: str,
    provider_order_reference: str,
    provider_validation_id: str,
    external_transaction_id: str,
    amount: Decimal,
    currency: str,
    occurred_at: datetime,
    payload_digest: str,
) -> dict[str, object]:
    """Persist immutable provider-validated risk-level-1 evidence without posting money."""
    tenant_id = str(UUID(tenant_id))
    if not isinstance(provider, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,63}", provider):
        raise ValueError("provider key must be a lowercase provider slug")
    if not isinstance(gateway_account_key, str) or not re.fullmatch(
        r"[a-z0-9][a-z0-9_-]{7,63}", gateway_account_key
    ):
        raise ValueError("payment gateway account key is invalid")
    amount, currency = _money(amount), _currency(currency)
    occurred_at = _aware(occurred_at, "provider transaction timestamp")
    for value, field, maximum in (
        (provider_order_reference, "provider order reference", 128),
        (provider_validation_id, "provider validation ID", 160),
        (external_transaction_id, "provider transaction ID", 160),
    ):
        if (
            not isinstance(value, str)
            or not value
            or value != value.strip()
            or len(value) > maximum
        ):
            raise ValueError(f"{field} is invalid")
    if not isinstance(payload_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", payload_digest):
        raise ValueError("provider validation digest must be a SHA-256 hex digest")
    if occurred_at > datetime.now(UTC) + timedelta(minutes=5):
        raise ValueError("provider transaction timestamp is too far in the future")

    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        ((
            f"gateway-risk-review:{tenant_id}:{provider}:{gateway_account_key}:"
            f"{provider_validation_id}"
        ),),
    )
    existing = connection.execute(
        """
        SELECT id, payload_digest, status, released_at, released_payment_id
          FROM payment_gateway_risk_reviews
         WHERE tenant_id = %s AND provider = %s AND gateway_account_key = %s
           AND provider_validation_id = %s
        """,
        (tenant_id, provider, gateway_account_key, provider_validation_id),
    ).fetchone()
    if existing is not None:
        if existing[1] != payload_digest:
            raise ValueError("provider validation ID was reused with different evidence")
        return {
            "risk_review_id": str(existing[0]),
            "status": "released" if existing[3] is not None else existing[2],
            "duplicate": True,
            "payment_id": str(existing[4]) if existing[4] is not None else None,
        }

    intent = connection.execute(
        """
        SELECT id, amount, currency, status, created_at, expires_at
          FROM payment_intents
         WHERE tenant_id = %s AND provider = %s AND gateway_account_key = %s
           AND provider_order_reference = %s
         FOR UPDATE
        """,
        (tenant_id, provider, gateway_account_key, provider_order_reference),
    ).fetchone()
    if intent is None:
        raise LookupError("payment intent not found for provider order reference")
    if intent[3] != "pending":
        raise ValueError("risk review must be recorded before payment confirmation")
    if amount != intent[1]:
        raise ValueError("provider amount does not match the payment intent")
    if currency != intent[2]:
        raise ValueError("provider currency does not match the payment intent")
    if occurred_at < intent[4] or occurred_at > intent[5]:
        raise ValueError("provider transaction timestamp is outside the payment intent validity window")

    reused_payment = connection.execute(
        """
        SELECT 1 FROM payments
         WHERE tenant_id = %s AND provider = %s AND gateway_account_key = %s
           AND external_transaction_id = %s
        """,
        (tenant_id, provider, gateway_account_key, external_transaction_id),
    ).fetchone()
    if reused_payment is not None:
        raise ValueError("provider transaction ID has already been posted")

    review_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO payment_gateway_risk_reviews (
            id, tenant_id, provider, gateway_account_key, payment_intent_id,
            provider_order_reference, provider_validation_id,
            external_transaction_id, amount, currency, provider_occurred_at,
            payload_digest, risk_level, status
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1, 'pending')
        """,
        (
            review_id, tenant_id, provider, gateway_account_key, str(intent[0]),
            provider_order_reference, provider_validation_id,
            external_transaction_id, amount, currency, occurred_at, payload_digest,
        ),
    )
    return {"risk_review_id": review_id, "status": "pending", "duplicate": False, "payment_id": None}


def process_verified_gateway_event(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    provider: str,
    gateway_account_key: str,
    event: VerifiedGatewayEvent,
    risk_review_id: str | None = None,
) -> dict[str, object]:
    """Process an already signature-verified provider event for one merchant account."""

    tenant_id = str(UUID(tenant_id))
    if not isinstance(provider, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,63}", provider):
        raise ValueError("provider key must be a lowercase provider slug")
    if not isinstance(gateway_account_key, str) or not re.fullmatch(
        r"[a-z0-9][a-z0-9_-]{7,63}", gateway_account_key
    ):
        raise ValueError("gateway account key is invalid")
    active_account = connection.execute(
        """
        SELECT 1 FROM payment_gateway_accounts
         WHERE tenant_id = %s AND provider = %s AND account_key = %s
           AND status = 'active'
        """,
        (tenant_id, provider, gateway_account_key),
    ).fetchone()
    if active_account is None:
        raise ValueError("payment gateway account is not active for this tenant")
    amount, currency = _money(event.amount), _currency(event.currency)
    occurred_at = _aware(event.occurred_at, "provider event timestamp")
    if occurred_at > datetime.now(UTC) + timedelta(minutes=5):
        raise ValueError("provider event timestamp is too far in the future")
    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"gateway-event:{tenant_id}:{provider}:{gateway_account_key}:{event.event_id}",),
    )
    existing_event = connection.execute(
        """
        SELECT payload_digest, outcome, payment_intent_id, payment_id
          FROM payment_gateway_events
         WHERE tenant_id = %s AND provider = %s AND gateway_account_key = %s
           AND provider_event_id = %s
        """,
        (tenant_id, provider, gateway_account_key, event.event_id),
    ).fetchone()
    if existing_event is not None:
        if existing_event[0] != event.payload_digest:
            raise ValueError("provider event ID was reused with a different payload")
        payment = (
            get_payment(connection, tenant_id=tenant_id, payment_id=str(existing_event[3]))
            if existing_event[3] is not None else None
        )
        return {
            "outcome": existing_event[1],
            "payment_intent_id": existing_event[2],
            "payment": payment,
            "duplicate": True,
        }

    intent = connection.execute(
        """
        SELECT id, subscriber_id, amount, currency, status, expires_at, created_at,
               payment_id
          FROM payment_intents
         WHERE tenant_id = %s AND provider = %s AND gateway_account_key = %s
           AND provider_order_reference = %s
         FOR UPDATE
        """,
        (tenant_id, provider, gateway_account_key, event.order_reference),
    ).fetchone()
    if intent is None:
        _insert_gateway_event(
            connection, tenant_id=tenant_id, provider=provider,
            gateway_account_key=gateway_account_key, event=event,
            outcome="rejected",
        )
        return {"outcome": "rejected", "payment_intent_id": None, "payment": None, "duplicate": False}

    intent_id = str(intent[0])
    normalized_review_id = str(UUID(risk_review_id)) if risk_review_id is not None else None
    risk_reviews = connection.execute(
        """
        SELECT id, provider, gateway_account_key, provider_order_reference,
               provider_validation_id, external_transaction_id, amount, currency,
               provider_occurred_at, payload_digest, status, released_at,
               released_payment_id
          FROM payment_gateway_risk_reviews
         WHERE tenant_id = %s AND payment_intent_id = %s
         FOR UPDATE
        """,
        (tenant_id, intent_id),
    ).fetchall()
    risk_review = None
    if normalized_review_id is None:
        if risk_reviews:
            _insert_gateway_event(
                connection, tenant_id=tenant_id, provider=provider,
                gateway_account_key=gateway_account_key, event=event,
                outcome="rejected", intent_id=intent_id,
            )
            return {
                "outcome": "rejected", "payment_intent_id": intent_id,
                "payment": None, "duplicate": False,
                "reason": "provider transaction requires its approved risk-review release",
            }
    else:
        if len(risk_reviews) != 1 or str(risk_reviews[0][0]) != normalized_review_id:
            raise ValueError("risk review does not belong to this payment intent")
        risk_review = risk_reviews[0]
        if (
            risk_review[1] != provider
            or risk_review[2] != gateway_account_key
            or risk_review[3] != event.order_reference
            or risk_review[5] != event.external_transaction_id
            or risk_review[6] != amount
            or risk_review[7] != currency
            or risk_review[8] != occurred_at
            or risk_review[9] != event.payload_digest
            or event.event_id != f"risk-review:{normalized_review_id}"
            or event.status != "confirmed"
        ):
            raise ValueError("release event does not match immutable risk review evidence")
        if risk_review[10] != "cleared" or risk_review[11] is not None:
            raise ValueError("risk review is not approved and awaiting release")

    if intent[4] == "confirmed":
        prior_payment = connection.execute(
            """
            SELECT id, external_transaction_id, amount, currency
              FROM payments
             WHERE tenant_id = %s AND payment_intent_id = %s
            """,
            (tenant_id, intent_id),
        ).fetchone()
        if (
            prior_payment is not None
            and prior_payment[1] == event.external_transaction_id
            and prior_payment[2] == amount
            and prior_payment[3] == currency
            and event.status == "confirmed"
        ):
            payment = get_payment(
                connection, tenant_id=tenant_id, payment_id=str(prior_payment[0])
            )
            _insert_gateway_event(
                connection, tenant_id=tenant_id, provider=provider,
                gateway_account_key=gateway_account_key, event=event,
                outcome="confirmed", intent_id=intent_id, payment_id=str(prior_payment[0]),
            )
            return {
                "outcome": "confirmed", "payment_intent_id": intent_id,
                "payment": payment, "duplicate": True,
            }
        _insert_gateway_event(
            connection, tenant_id=tenant_id, provider=provider,
            gateway_account_key=gateway_account_key, event=event,
            outcome="rejected", intent_id=intent_id,
        )
        return {"outcome": "rejected", "payment_intent_id": intent_id, "payment": None, "duplicate": False}

    if intent[4] != "pending":
        _insert_gateway_event(
            connection, tenant_id=tenant_id, provider=provider,
            gateway_account_key=gateway_account_key, event=event,
            outcome="rejected", intent_id=intent_id,
        )
        return {"outcome": "rejected", "payment_intent_id": intent_id, "payment": None, "duplicate": False}

    rejection = None
    if amount != intent[2]:
        rejection = "provider amount does not match the payment intent"
    elif currency != intent[3]:
        rejection = "provider currency does not match the payment intent"
    elif occurred_at < intent[6] or occurred_at > intent[5]:
        rejection = "provider event timestamp is outside the payment intent validity window"
    if rejection is not None:
        _insert_gateway_event(
            connection, tenant_id=tenant_id, provider=provider,
            gateway_account_key=gateway_account_key, event=event,
            outcome="rejected", intent_id=intent_id,
        )
        return {
            "outcome": "rejected", "payment_intent_id": intent_id,
            "payment": None, "duplicate": False, "reason": rejection,
        }

    if event.status == "pending":
        _insert_gateway_event(
            connection, tenant_id=tenant_id, provider=provider,
            gateway_account_key=gateway_account_key, event=event,
            outcome="pending", intent_id=intent_id,
        )
        return {"outcome": "pending", "payment_intent_id": intent_id, "payment": None, "duplicate": False}
    if event.status in {"failed", "cancelled"}:
        connection.execute(
            "UPDATE payment_intents SET status = %s WHERE tenant_id = %s AND id = %s",
            (event.status, tenant_id, intent_id),
        )
        _insert_gateway_event(
            connection, tenant_id=tenant_id, provider=provider,
            gateway_account_key=gateway_account_key, event=event,
            outcome=event.status, intent_id=intent_id,
        )
        return {
            "outcome": event.status, "payment_intent_id": intent_id,
            "payment": None, "duplicate": False,
        }

    reused_transaction = connection.execute(
        """
        SELECT id, payment_intent_id FROM payments
         WHERE tenant_id = %s AND provider = %s AND gateway_account_key = %s
           AND external_transaction_id = %s
        """,
        (tenant_id, provider, gateway_account_key, event.external_transaction_id),
    ).fetchone()
    if reused_transaction is not None:
        _insert_gateway_event(
            connection, tenant_id=tenant_id, provider=provider,
            gateway_account_key=gateway_account_key, event=event,
            outcome="rejected", intent_id=intent_id,
        )
        return {"outcome": "rejected", "payment_intent_id": intent_id, "payment": None, "duplicate": False}

    now = datetime.now(UTC)
    gateway_idempotency_digest = hashlib.sha256(
        f"{provider}:{gateway_account_key}:{event.event_id}".encode()
    ).hexdigest()
    payment = _post_confirmed_payment(
        connection,
        tenant_id=tenant_id,
        subscriber_id=str(intent[1]),
        amount=amount,
        currency=currency,
        channel="gateway",
        source_kind="gateway",
        provider=provider,
        gateway_account_key=gateway_account_key,
        external_transaction_id=event.external_transaction_id,
        reference=event.external_transaction_id,
        reason="Verified gateway payment confirmation",
        payer_name=None,
        received_at=occurred_at,
        confirmed_at=now,
        idempotency_key=f"gateway:{gateway_idempotency_digest}",
        request_digest=event.payload_digest,
        created_by=None,
        payment_intent_id=intent_id,
    )
    connection.execute(
        """
        UPDATE payment_intents
           SET status = 'confirmed', confirmed_at = %s, payment_id = %s
         WHERE tenant_id = %s AND id = %s
        """,
        (now, payment["id"], tenant_id, intent_id),
    )
    if risk_review is not None:
        released = connection.execute(
            """
            UPDATE payment_gateway_risk_reviews
               SET released_at = %s, released_payment_id = %s
             WHERE tenant_id = %s AND id = %s AND status = 'cleared'
               AND released_at IS NULL AND released_payment_id IS NULL
            RETURNING id
            """,
            (now, payment["id"], tenant_id, normalized_review_id),
        ).fetchone()
        if released is None:
            raise ValueError("risk review was already released or is no longer eligible")

    _insert_gateway_event(
        connection, tenant_id=tenant_id, provider=provider,
        gateway_account_key=gateway_account_key, event=event,
        outcome="confirmed", intent_id=intent_id, payment_id=str(payment["id"]),
    )
    return {
        "outcome": "confirmed", "payment_intent_id": intent_id,
        "payment": payment, "duplicate": False,
    }


def get_payment(
    connection: psycopg.Connection, *, tenant_id: str, payment_id: str
) -> dict[str, object]:
    tenant_id, payment_id = str(UUID(tenant_id)), str(UUID(payment_id))
    row = connection.execute(
        """
        SELECT id, subscriber_id, payment_number, amount, currency, channel,
               source_kind, provider, gateway_account_key, external_transaction_id, reference,
               reason, payer_name, received_at, confirmed_at, journal_entry_id,
               created_by, payment_intent_id, created_at
          FROM payments
         WHERE tenant_id = %s AND id = %s
        """,
        (tenant_id, payment_id),
    ).fetchone()
    if row is None:
        raise LookupError("payment not found in the active tenant")
    keys = (
        "id", "subscriber_id", "payment_number", "amount", "currency", "channel",
        "source_kind", "provider", "gateway_account_key", "external_transaction_id", "reference",
        "reason", "payer_name", "received_at", "confirmed_at", "journal_entry_id",
        "created_by", "payment_intent_id", "created_at",
    )
    return dict(zip(keys, row))


def get_payment_intent(
    connection: psycopg.Connection, *, tenant_id: str, intent_id: str
) -> dict[str, object]:
    tenant_id, intent_id = str(UUID(tenant_id)), str(UUID(intent_id))
    row = connection.execute(
        """
        SELECT id, subscriber_id, provider, gateway_account_key, provider_order_reference, amount,
               currency, status, expires_at, created_at, confirmed_at, payment_id
          FROM payment_intents
         WHERE tenant_id = %s AND id = %s
        """,
        (tenant_id, intent_id),
    ).fetchone()
    if row is None:
        raise LookupError("payment intent not found in the active tenant")
    keys = (
        "id", "subscriber_id", "provider", "gateway_account_key", "provider_order_reference",
        "amount", "currency", "status", "expires_at", "created_at", "confirmed_at", "payment_id",
    )
    return dict(zip(keys, row))


def list_payments(
    connection: psycopg.Connection,
    *,
    tenant_id: str,
    subscriber_id: str | None = None,
    channel: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, object]:
    tenant_id = str(UUID(tenant_id))
    if subscriber_id is not None:
        subscriber_id = str(UUID(subscriber_id))
    if channel is not None and channel not in _CHANNELS | {"gateway"}:
        raise ValueError("unsupported payment channel")
    if not 1 <= limit <= 100 or not 0 <= offset <= 1_000_000:
        raise ValueError("payment pagination is outside the allowed bounds")
    filters = ["tenant_id = %s"]
    params: list[object] = [tenant_id]
    if subscriber_id is not None:
        filters.append("subscriber_id = %s")
        params.append(subscriber_id)
    if channel is not None:
        filters.append("channel = %s")
        params.append(channel)
    where = " AND ".join(filters)
    total = connection.execute(
        f"SELECT COUNT(*) FROM payments WHERE {where}", params
    ).fetchone()[0]
    rows = connection.execute(
        f"""
        SELECT id, subscriber_id, payment_number, amount, currency, channel,
               source_kind, gateway_account_key, reference, received_at, confirmed_at
          FROM payments
         WHERE {where}
         ORDER BY confirmed_at DESC, id DESC
         LIMIT %s OFFSET %s
        """,
        (*params, limit, offset),
    ).fetchall()
    keys = (
        "id", "subscriber_id", "payment_number", "amount", "currency",
        "channel", "source_kind", "gateway_account_key", "reference", "received_at", "confirmed_at",
    )
    return {
        "items": [dict(zip(keys, row)) for row in rows],
        "total": total, "limit": limit, "offset": offset,
    }
