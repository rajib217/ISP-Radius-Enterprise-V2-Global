"""Read-only subscriber detail and subscriber-targeted audit history."""
from __future__ import annotations

from uuid import UUID

from isp_radius.persistence.accounting_repository import Connection

_MAX_EVENTS = 50
_MAX_OFFSET = 100_000

_DETAIL = """
SELECT s.id, s.username, s.full_name, s.status, s.created_at,
       p.id, p.code, p.name, p.price, p.currency,
       p.billing_period_days, p.download_bps, p.upload_bps, p.enabled
  FROM subscribers AS s
  JOIN service_plans AS p
    ON p.tenant_id = s.tenant_id AND p.id = s.service_plan_id
 WHERE s.tenant_id = %s AND s.id = %s
"""

_AUDIT = """
SELECT e.id, e.action, e.actor_kind, u.email, e.created_at,
       e.metadata ->> 'channel',
       e.metadata ->> 'status',
       e.metadata ->> 'contact_version'
  FROM operator_audit_events AS e
  LEFT JOIN operator_users AS u ON u.id = e.actor_user_id
 WHERE e.tenant_id = %s
   AND e.target_type = 'subscriber'
   AND e.target_id = %s
 ORDER BY e.created_at DESC, e.id DESC
 LIMIT %s OFFSET %s
"""


def get_subscriber_detail(
    connection: Connection, *, tenant_id: str, subscriber_id: str,
    event_limit: int = 20, event_offset: int = 0,
) -> dict[str, object] | None:
    """Return a subscriber, its tenant-owned plan, and bounded audit history."""
    try:
        tenant = str(UUID(tenant_id))
        subscriber = str(UUID(subscriber_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("tenant_id and subscriber_id must be valid UUIDs") from exc
    if type(event_limit) is not int or not 1 <= event_limit <= _MAX_EVENTS:
        raise ValueError(f"event_limit must be between 1 and {_MAX_EVENTS}")
    if type(event_offset) is not int or not 0 <= event_offset <= _MAX_OFFSET:
        raise ValueError(f"event_offset must be between 0 and {_MAX_OFFSET}")

    cursor = connection.cursor()
    try:
        cursor.execute(_DETAIL, (tenant, subscriber))
        row = cursor.fetchone()
        if row is None:
            return None
        cursor.execute(_AUDIT, (tenant, subscriber, event_limit + 1, event_offset))
        event_rows = cursor.fetchall()
        audit_has_more = len(event_rows) > event_limit
        events = [
            {
                "id": str(event[0]),
                "action": str(event[1]),
                "actor_kind": str(event[2]),
                "actor_email": str(event[3]) if event[3] else None,
                "created_at": event[4].isoformat(),
                "channel": event[5],
                "status": event[6],
                "contact_version": int(event[7]) if event[7] is not None else None,
            }
            for event in event_rows[:event_limit]
        ]
        return {
            "subscriber": {
                "id": str(row[0]), "username": row[1], "full_name": row[2],
                "status": row[3], "created_at": row[4].isoformat(),
            },
            "service_plan": {
                "id": str(row[5]), "code": row[6], "name": row[7],
                "price": str(row[8]), "currency": row[9],
                "billing_period_days": row[10], "download_bps": row[11],
                "upload_bps": row[12], "enabled": row[13],
            },
            "audit_events": events,
            "audit_limit": event_limit,
            "audit_offset": event_offset,
            "audit_has_more": audit_has_more,
        }
    finally:
        cursor.close()
