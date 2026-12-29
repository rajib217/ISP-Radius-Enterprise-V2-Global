"""Tenant-scoped, read-only subscriber directory queries."""
from __future__ import annotations

from uuid import UUID

from isp_radius.persistence.accounting_repository import Connection

_MAX_PAGE_SIZE = 100
_MAX_OFFSET = 1_000_000
_VALID_STATUSES = {"pending", "active", "suspended", "terminated"}

_COUNT = """
SELECT count(*)
  FROM subscribers AS s
 WHERE s.tenant_id = %s
   AND (%s::text IS NULL OR s.status = %s)
   AND (
       %s::text IS NULL
       OR lower(s.username) LIKE %s
       OR lower(s.full_name) LIKE %s
   )
"""

_LIST = """
SELECT s.id, s.username, s.full_name, s.status,
       s.service_plan_id, p.code, p.name, p.price, p.currency,
       p.billing_period_days, p.download_bps, p.upload_bps,
       s.created_at
  FROM subscribers AS s
  JOIN service_plans AS p
    ON p.tenant_id = s.tenant_id AND p.id = s.service_plan_id
 WHERE s.tenant_id = %s
   AND (%s::text IS NULL OR s.status = %s)
   AND (
       %s::text IS NULL
       OR lower(s.username) LIKE %s
       OR lower(s.full_name) LIKE %s
   )
 ORDER BY s.created_at DESC, s.id
 LIMIT %s OFFSET %s
"""


def _validate_tenant(tenant_id: str) -> str:
    try:
        return str(UUID(tenant_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("tenant_id must be a valid UUID") from exc


def list_subscriber_directory(
    connection: Connection,
    *,
    tenant_id: str,
    status: str | None = None,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, object]:
    """Return a bounded subscriber page and exact total for one tenant."""
    normalized_tenant_id = _validate_tenant(tenant_id)
    if status is not None and status not in _VALID_STATUSES:
        raise ValueError("status must be pending, active, suspended, terminated, or None")
    if type(limit) is not int or not 1 <= limit <= _MAX_PAGE_SIZE:
        raise ValueError(f"limit must be an integer between 1 and {_MAX_PAGE_SIZE}")
    if type(offset) is not int or not 0 <= offset <= _MAX_OFFSET:
        raise ValueError(f"offset must be an integer between 0 and {_MAX_OFFSET}")
    if search is not None and (not isinstance(search, str) or len(search) > 128):
        raise ValueError("search must be a string of at most 128 characters")

    normalized_search = search.strip().lower() if search else ""
    search_pattern = f"{normalized_search}%" if normalized_search else None
    filter_parameters = (
        normalized_tenant_id, status, status,
        search_pattern, search_pattern, search_pattern,
    )
    cursor = connection.cursor()
    try:
        cursor.execute(_COUNT, filter_parameters)
        total_row = cursor.fetchone()
        total = int(total_row[0]) if total_row else 0
        cursor.execute(_LIST, (*filter_parameters, limit, offset))
        rows = cursor.fetchall()
        keys = (
            "id", "username", "full_name", "status", "service_plan_id",
            "plan_code", "plan_name", "plan_price", "currency",
            "billing_period_days", "download_bps", "upload_bps", "created_at",
        )
        items = [dict(zip(keys, row, strict=True)) for row in rows]
        return {
            "items": items,
            "total": total,
            "limit": limit,
            "offset": offset,
            "has_more": offset + len(items) < total,
        }
    finally:
        cursor.close()
