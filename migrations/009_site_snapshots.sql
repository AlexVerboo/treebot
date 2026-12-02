-- 009_site_snapshots: pages that are expensive to build are computed once, after the night
-- ingestion (or a backfill), and stored here. The site reads one row instead of rebuilding a
-- year of encounters on every cache miss (Render's free plan is slow at that, and its process
-- cache is lost every time the service sleeps).
--   key 'most_wanted': {"page": /api/most-wanted, "blacklist": /api/blacklist}
CREATE TABLE site_snapshots (
    key        text PRIMARY KEY,
    payload    jsonb NOT NULL,
    built_at   timestamptz NOT NULL DEFAULT now()
);
