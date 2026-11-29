-- 004_game_nights: TreeBot v2.0 Phase 3.5 (game-night calendar).
-- One row per night (Mexico City evening, 16:00 to 10:00 the next morning, see nights.py).
-- nights.py rebuilds games / W-L-T / summary / attendance from the stored matches after every
-- ingestion and in the 6 am job; it never asks Halo. The bot also creates the row (games = 0)
-- when somebody says ggs before the first ingestion of the night, to remember when it was said.

CREATE TABLE game_nights (
    night_date        date PRIMARY KEY,             -- evening the session started (Mexico City)
    games             integer NOT NULL DEFAULT 0,   -- group games (2+ members on the same team)
    wins              integer NOT NULL DEFAULT 0,
    losses            integer NOT NULL DEFAULT 0,
    ties              integer NOT NULL DEFAULT 0,
    first_game_at     timestamptz,
    last_game_at      timestamptz,
    summary           jsonb,                        -- same content as ggs: matches + leaders
    ggs_requested_at  timestamptz,                  -- first ggs said that night, before 06:00
    auto_posted_at    timestamptz,                  -- the 6 am recap's lock (never posts twice)
    updated_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX game_nights_with_games ON game_nights (night_date DESC) WHERE games > 0;

-- Who came: members with at least one group game that night. Only who came, never who did not.
CREATE TABLE night_attendance (
    night_date  date   NOT NULL REFERENCES game_nights ON DELETE CASCADE,
    xuid        bigint NOT NULL REFERENCES players,
    games       integer NOT NULL,                   -- group games they played that night
    PRIMARY KEY (night_date, xuid)
);
CREATE INDEX night_attendance_xuid ON night_attendance (xuid, night_date DESC);
