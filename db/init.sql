-- API keys per source
CREATE TABLE IF NOT EXISTS api_keys (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id   TEXT NOT NULL UNIQUE,
    key_hash    TEXT NOT NULL,           -- SHA-256 hex digest of the raw key (see app/auth.py)
    destination_url TEXT NOT NULL,       -- where to forward events from this source
    rate_limit_rps  INT NOT NULL DEFAULT 10,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at  TIMESTAMPTZ
);

-- Inbound webhook events
CREATE TABLE IF NOT EXISTS events (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id       TEXT NOT NULL REFERENCES api_keys(source_id),
    idempotency_key TEXT,
    payload         JSONB NOT NULL,
    headers         JSONB NOT NULL DEFAULT '{}',
    status          TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending','delivering','succeeded','failed','dead_lettered')),
    attempt_count   INT NOT NULL DEFAULT 0,
    received_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS events_idempotency
    ON events (source_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS events_pending
    ON events (next_attempt_at)
    WHERE status IN ('pending', 'failed');

-- Append-only delivery attempt audit log
CREATE TABLE IF NOT EXISTS delivery_attempts (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    event_id        UUID NOT NULL REFERENCES events(id),
    attempt_number  INT NOT NULL,
    destination_url TEXT NOT NULL,
    request_headers JSONB NOT NULL DEFAULT '{}',
    response_status INT,
    response_body   TEXT,
    error_detail    TEXT,
    outcome         TEXT NOT NULL CHECK (outcome IN ('succeeded','failed','dead_lettered')),
    attempted_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS delivery_attempts_event
    ON delivery_attempts (event_id, attempt_number);
