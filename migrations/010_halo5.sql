-- 010_halo5: the Halo 5: Guardians archive (/halo5). Halo 5 is frozen, so all of this is filled
-- once by hand (Database workflow: halo5-sync, halo5-history) and the page only reads the
-- precomputed snapshot in site_snapshots (key 'halo5'). The site never calls the Halo 5 API.
--   h5_players        one row per current Tree: service records + Spartan render and emblem
--   h5_matches        every match found in the Trees' Halo 5 histories (day only: the API
--                     gives no time of day)
--   h5_match_players  which Trees played each match (2+ Trees = a group game)
--   h5_scan           where each Tree's history paging stopped (it resumes there)

CREATE TABLE h5_players (
    xuid          bigint PRIMARY KEY REFERENCES players,
    gamertag      text NOT NULL,                -- as Halo 5 spells it
    spartan_rank  smallint,
    arena         jsonb,                        -- summarized ArenaStats
    warzone       jsonb,                        -- summarized WarzoneStat
    spartan_png   bytea,
    emblem_png    bytea,
    synced_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE h5_matches (
    match_id        uuid PRIMARY KEY,
    day             date NOT NULL,
    map_id          text,                       -- base map (several maps share one)
    map_variant_id  text,                       -- the map that was played
    mode_id         text                        -- game base variant (Slayer, CTF, ...)
);
CREATE INDEX h5_matches_day ON h5_matches (day);

CREATE TABLE h5_match_players (
    match_id  uuid NOT NULL REFERENCES h5_matches ON DELETE CASCADE,
    xuid      bigint NOT NULL REFERENCES players,
    result    smallint,                         -- 0 DNF, 1 lost, 2 tied, 3 won
    PRIMARY KEY (match_id, xuid)
);
CREATE INDEX h5_match_players_xuid ON h5_match_players (xuid);

CREATE TABLE h5_scan (
    xuid        bigint PRIMARY KEY REFERENCES players,
    next_start  integer NOT NULL DEFAULT 0,
    pages       integer NOT NULL DEFAULT 0,
    matches     integer NOT NULL DEFAULT 0,
    done_at     timestamptz,
    updated_at  timestamptz NOT NULL DEFAULT now()
);
