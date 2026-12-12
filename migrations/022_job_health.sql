-- 022_job_health: consecutive failures of background jobs (clips sync first), so a passing
-- hiccup of an outside service (YouTube's feed answering 503 for a few minutes) does not alert
-- #bot-alerts, but the same failure in several runs in a row does.
CREATE TABLE IF NOT EXISTS job_health (
    job         text PRIMARY KEY,
    fails       integer NOT NULL DEFAULT 0,       -- consecutive failed runs
    last_ok     timestamptz,
    last_error  text,
    updated_at  timestamptz NOT NULL DEFAULT now()
);
