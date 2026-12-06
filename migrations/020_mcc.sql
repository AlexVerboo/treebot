-- 020_mcc: Halo: MCC matches and service records from Halo Waypoint (mcc.py).
--
-- The Waypoint MCC API only keeps each player's last ~100 matches, so they are saved on every
-- ingestion run: what is stored here is the only history that will exist past that window.
-- A match has no id and no list of players: one row per member and match, keyed by the time
-- Waypoint gives (datePlayed). The same group game shows in several members' rows with start
-- times 1-2 s apart (group games and nights come later, from this table only).
--
-- mcc_service_records: the latest lifetime service record per member, as Waypoint sends it.

CREATE TABLE IF NOT EXISTS mcc_matches (
    xuid         bigint      NOT NULL REFERENCES players,
    played_at    timestamptz NOT NULL,
    title        text        NOT NULL,       -- haloTitleId: Halo1, Halo2, Groundhog (H2A), Halo3, Halo4, HaloReach
    map_id       integer,
    category_id  integer,                    -- gameCategoryId (mode)
    duration_s   integer,
    won          boolean,
    standing     integer,
    score        integer,
    kills        integer,
    deaths       integer,
    assists      integer,
    headshots    integer,
    medals       integer,
    data         jsonb       NOT NULL,       -- the match as Waypoint sent it
    fetched_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (xuid, played_at)
);

CREATE INDEX IF NOT EXISTS mcc_matches_played_at ON mcc_matches (played_at);

CREATE TABLE IF NOT EXISTS mcc_service_records (
    xuid        bigint      PRIMARY KEY REFERENCES players,
    data        jsonb       NOT NULL,
    fetched_at  timestamptz NOT NULL DEFAULT now()
);
