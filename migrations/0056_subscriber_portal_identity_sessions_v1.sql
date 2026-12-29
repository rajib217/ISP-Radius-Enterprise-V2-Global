-- Dedicated subscriber browser identities, one-time login challenges and web sessions.
-- This boundary is separate from RADIUS credentials and operator sessions.
BEGIN;

CREATE TABLE subscriber_portal_identities (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    subscriber_id UUID NOT NULL,
    auth_channel VARCHAR(8) NOT NULL CHECK (auth_channel IN ('email', 'phone')),
    contact_version INTEGER NOT NULL CHECK (contact_version BETWEEN 1 AND 2147483647),
    status VARCHAR(16) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'suspended', 'disabled')),
    enrolled_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_authenticated_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, subscriber_id),
    UNIQUE (tenant_id, subscriber_id, id),
    FOREIGN KEY (tenant_id, subscriber_id)
        REFERENCES subscriber_contact_profiles (tenant_id, subscriber_id) ON DELETE RESTRICT,
    CHECK (last_authenticated_at IS NULL OR last_authenticated_at >= enrolled_at)
);

CREATE INDEX subscriber_portal_identities_status_idx
    ON subscriber_portal_identities (tenant_id, status, updated_at DESC);

CREATE TABLE subscriber_portal_login_challenges (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    subscriber_id UUID NOT NULL,
    identity_id UUID NOT NULL,
    channel VARCHAR(8) NOT NULL CHECK (channel IN ('email', 'phone')),
    contact_version INTEGER NOT NULL CHECK (contact_version BETWEEN 1 AND 2147483647),
    code_digest CHAR(64) NOT NULL CHECK (code_digest ~ '^[0-9a-f]{64}$'),
    status VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'consumed', 'locked', 'expired', 'cancelled')),
    attempts SMALLINT NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 5),
    expires_at TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, subscriber_id, identity_id)
        REFERENCES subscriber_portal_identities (tenant_id, subscriber_id, id) ON DELETE RESTRICT,
    CHECK (expires_at > created_at),
    CHECK ((status = 'consumed') = (consumed_at IS NOT NULL))
);

CREATE UNIQUE INDEX subscriber_portal_one_pending_challenge_idx
    ON subscriber_portal_login_challenges (identity_id)
    WHERE status = 'pending';

CREATE INDEX subscriber_portal_challenges_expiry_idx
    ON subscriber_portal_login_challenges (expires_at)
    WHERE status = 'pending';

CREATE TABLE subscriber_portal_sessions (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    subscriber_id UUID NOT NULL,
    identity_id UUID NOT NULL,
    token_hash CHAR(64) NOT NULL UNIQUE
        CHECK (token_hash ~ '^[0-9a-f]{64}$'),
    csrf_token_hash CHAR(64) NOT NULL
        CHECK (csrf_token_hash ~ '^[0-9a-f]{64}$'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    remote_ip INET,
    user_agent VARCHAR(512),
    FOREIGN KEY (tenant_id, subscriber_id, identity_id)
        REFERENCES subscriber_portal_identities (tenant_id, subscriber_id, id) ON DELETE RESTRICT,
    CHECK (expires_at > created_at),
    CHECK (last_seen_at >= created_at),
    CHECK (revoked_at IS NULL OR revoked_at >= created_at)
);

CREATE INDEX subscriber_portal_sessions_active_idx
    ON subscriber_portal_sessions (tenant_id, subscriber_id, expires_at)
    WHERE revoked_at IS NULL;

CREATE INDEX subscriber_portal_sessions_expiry_idx
    ON subscriber_portal_sessions (expires_at);

CREATE TABLE subscriber_portal_audit_events (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    subscriber_id UUID NOT NULL,
    identity_id UUID,
    action VARCHAR(96) NOT NULL,
    remote_ip INET,
    user_agent VARCHAR(512),
    correlation_id VARCHAR(128),
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb
        CHECK (jsonb_typeof(metadata) = 'object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, subscriber_id)
        REFERENCES subscribers (tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, subscriber_id, identity_id)
        REFERENCES subscriber_portal_identities (tenant_id, subscriber_id, id) ON DELETE RESTRICT
);

CREATE INDEX subscriber_portal_audit_tenant_created_idx
    ON subscriber_portal_audit_events (tenant_id, created_at DESC);
CREATE INDEX subscriber_portal_audit_subscriber_created_idx
    ON subscriber_portal_audit_events (tenant_id, subscriber_id, created_at DESC);

CREATE FUNCTION prevent_subscriber_portal_audit_mutation()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'subscriber portal audit events are append-only';
END;
$$;

CREATE TRIGGER subscriber_portal_audit_events_append_only
BEFORE UPDATE OR DELETE ON subscriber_portal_audit_events
FOR EACH ROW EXECUTE FUNCTION prevent_subscriber_portal_audit_mutation();

-- A contact-profile change invalidates pending login challenges and all active
-- browser sessions. A new challenge can only be issued after the new contact
-- value has been verified and the identity's contact_version is refreshed.
CREATE FUNCTION invalidate_subscriber_portal_access_on_contact_change()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.contact_version IS DISTINCT FROM OLD.contact_version THEN
        UPDATE subscriber_portal_login_challenges
           SET status = 'cancelled'
         WHERE tenant_id = NEW.tenant_id
           AND subscriber_id = NEW.subscriber_id
           AND status = 'pending';

        UPDATE subscriber_portal_sessions
           SET revoked_at = now()
         WHERE tenant_id = NEW.tenant_id
           AND subscriber_id = NEW.subscriber_id
           AND revoked_at IS NULL;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER subscriber_contact_profiles_invalidate_portal_access
AFTER UPDATE ON subscriber_contact_profiles
FOR EACH ROW EXECUTE FUNCTION invalidate_subscriber_portal_access_on_contact_change();

COMMIT;
