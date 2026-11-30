-- 005_rivals: TreeBot v2.0 Phase 4 (Most Wanted).
-- Until now only members were stored. From here every other human player of a fetched match is
-- stored too, so the bot can find the rivals the group keeps running into. Whether a rival was
-- an opponent in a given match depends on that match's teams, so the "group game" rule stays in
-- Python (nights.group_games) and is not repeated in SQL.

-- Everyone who is not a member. gamertag / gamerpic are NULL until ingest.py looks the profile
-- up (only for the rivals that matter: see most_wanted.py), because a match only carries xuids.
CREATE TABLE rivals (
    xuid        bigint PRIMARY KEY,
    gamertag    text,
    gamerpic    text,
    profile_at  timestamptz,                    -- last profile lookup
    first_seen  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX rivals_gamertag ON rivals (lower(gamertag));

-- One row per non-member per match (teammates from matchmaking included).
CREATE TABLE match_rivals (
    match_id        uuid NOT NULL REFERENCES matches ON DELETE CASCADE,
    xuid            bigint NOT NULL REFERENCES rivals,
    start_time      timestamptz NOT NULL,       -- copy of matches.start_time for the index
    team_id         smallint,
    outcome         text,
    rank            smallint,
    kills           integer,
    deaths          integer,
    assists         integer,
    damage_dealt    integer,
    damage_taken    integer,
    accuracy        numeric(5, 2),
    score           integer,
    personal_score  integer,
    time_played_s   integer,
    PRIMARY KEY (match_id, xuid)
);
CREATE INDEX match_rivals_xuid_time ON match_rivals (xuid, start_time DESC);

-- true once the match's rivals were saved. Matches stored before this migration start as
-- false: "python ingest.py --rivals" fetches the group ones again to add their rivals.
ALTER TABLE matches ADD COLUMN rivals_saved boolean NOT NULL DEFAULT false;

-- The rivals the group declared by hand: Google Sheets, sheet "Most Wanted" (source of truth;
-- every sync replaces this table). xuid is NULL while the gamertag could not be found in Xbox.
CREATE TABLE nemeses (
    gamertag     text PRIMARY KEY,              -- as written in the sheet
    xuid         bigint,
    alias        text,
    notes        text,
    declared_by  text,
    declared_on  date,
    position     integer NOT NULL DEFAULT 0,    -- row order in the sheet
    synced_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX nemeses_xuid ON nemeses (xuid);
