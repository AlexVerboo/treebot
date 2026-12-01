-- 008_history_queue: full match history of the members (TreeBot v2.0).
-- The normal ingestion only looks back hours or days. This fills everything Halo Infinite keeps
-- (back to the game's launch, Nov 2021) in short scheduled blocks, without repeating work:
--   1) history_scan: where each member's history paging stopped (it resumes there).
--   2) history_queue: matches found in the histories that still miss a member row.
--      The fill step fetches them newest first and marks them done.

CREATE TABLE history_scan (
    xuid        bigint PRIMARY KEY REFERENCES players,
    next_start  integer NOT NULL DEFAULT 0,     -- history offset to read next (25 per page)
    pages       integer NOT NULL DEFAULT 0,
    queued      integer NOT NULL DEFAULT 0,     -- matches this member added to the queue
    oldest      timestamptz,                    -- oldest match seen so far
    done_at     timestamptz,                    -- reached the end of the history
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE history_queue (
    match_id    uuid PRIMARY KEY,
    start_time  timestamptz NOT NULL,
    xuids       bigint[] NOT NULL,              -- members that played it (from the histories)
    status      text NOT NULL DEFAULT 'pending',  -- 'pending' | 'done' | 'failed'
    tries       smallint NOT NULL DEFAULT 0,
    last_error  text,
    queued_at   timestamptz NOT NULL DEFAULT now(),
    done_at     timestamptz
);
CREATE INDEX history_queue_pending ON history_queue (start_time DESC) WHERE status = 'pending';
