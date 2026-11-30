-- Bounded, audited administrative replay metadata for notification dead letters.
BEGIN;

ALTER TABLE operator_security_notification_outbox
    ADD COLUMN replay_count INTEGER NOT NULL DEFAULT 0
        CHECK (replay_count BETWEEN 0 AND 10),
    ADD COLUMN last_replayed_at TIMESTAMPTZ,
    ADD COLUMN last_replayed_by_user_id UUID
        REFERENCES operator_users(id) ON DELETE RESTRICT,
    ADD CONSTRAINT operator_notification_replay_actor_pair_check
        CHECK ((last_replayed_at IS NULL) = (last_replayed_by_user_id IS NULL)),
    ADD CONSTRAINT operator_notification_replay_time_check
        CHECK (last_replayed_at IS NULL OR last_replayed_at >= created_at);

COMMIT;
