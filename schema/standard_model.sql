-- Standard data model extension tables for PostgreSQL (development DB).
-- These are the skill's OWN tables (prefix em_), kept separate from listmonk's
-- native tables. The skill/analysis layer sees only the standard model; these
-- physical tables are an implementation detail mapped by db.py PostgresAdapter.
-- Safe to run alongside listmonk in the same database.

CREATE TABLE IF NOT EXISTS em_subscribers (
    id              BIGSERIAL PRIMARY KEY,
    email           TEXT UNIQUE NOT NULL,
    name            TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'active',       -- active|unsubscribed|blacklisted
    tags            JSONB NOT NULL DEFAULT '[]'::jsonb,
    subscribed_at   TIMESTAMPTZ,
    last_engaged_at TIMESTAMPTZ,                          -- F5 behavior write-back
    engagement_score REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_em_sub_status ON em_subscribers(status);
CREATE INDEX IF NOT EXISTS idx_em_sub_engaged ON em_subscribers(last_engaged_at);

CREATE TABLE IF NOT EXISTS em_campaigns (
    id          BIGINT PRIMARY KEY,                       -- listmonk campaign id
    subject     TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'draft',           -- draft|scheduled|running|paused|cancelled|finished
    to_send     INTEGER NOT NULL DEFAULT 0,
    sent        INTEGER NOT NULL DEFAULT 0,              -- submitted to SMTP, not delivered
    send_at     TIMESTAMPTZ,
    started_at  TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS em_stats_snapshots (
    id           BIGSERIAL PRIMARY KEY,
    campaign_id  BIGINT NOT NULL REFERENCES em_campaigns(id),
    sent         INTEGER NOT NULL DEFAULT 0,
    delivered    INTEGER NOT NULL DEFAULT 0,
    views        INTEGER NOT NULL DEFAULT 0,
    clicks       INTEGER NOT NULL DEFAULT 0,
    bounces      INTEGER NOT NULL DEFAULT 0,
    complaints   INTEGER NOT NULL DEFAULT 0,
    unsubscribes INTEGER NOT NULL DEFAULT 0,
    captured_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_em_stats_cid_time ON em_stats_snapshots(campaign_id, captured_at);

CREATE TABLE IF NOT EXISTS em_provider_profiles (
    name           TEXT PRIMARY KEY,                     -- e.g. ses, postmark, smtp-generic
    max_per_day    INTEGER NOT NULL,
    rate_per_min   INTEGER NOT NULL,
    supports_batch BOOLEAN NOT NULL DEFAULT TRUE,
    bounce_webhook BOOLEAN NOT NULL DEFAULT FALSE,
    credential_ref TEXT NOT NULL DEFAULT '',             -- name of env var / secret, NEVER a plaintext key
    notes          TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS em_confirm_packets (
    id           BIGSERIAL PRIMARY KEY,
    campaign_id  BIGINT,
    packet       JSONB NOT NULL,                         -- the 6-item confirmation package
    approved_by  TEXT,
    approved_at  TIMESTAMPTZ,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS em_action_logs (
    id         BIGSERIAL PRIMARY KEY,
    ts         TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor      TEXT NOT NULL,                            -- agent|user
    tool       TEXT NOT NULL,
    args       JSONB NOT NULL DEFAULT '{}'::jsonb,
    result     TEXT,
    note       TEXT
);
CREATE INDEX IF NOT EXISTS idx_em_action_ts ON em_action_logs(ts);
