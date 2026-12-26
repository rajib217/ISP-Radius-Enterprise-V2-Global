-- Prefix-search indexes for the tenant-scoped operator subscriber directory.
BEGIN;

CREATE INDEX subscribers_tenant_username_prefix_idx
    ON subscribers (tenant_id, lower(username) text_pattern_ops);
CREATE INDEX subscribers_tenant_full_name_prefix_idx
    ON subscribers (tenant_id, lower(full_name) text_pattern_ops);

COMMIT;
