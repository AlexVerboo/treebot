-- 007_honorary_trees: Wingmen (TreeBot v2.0, Phase 4).
-- Wingmen are the non-members who keep playing ON the group's team. They come from match_rivals
-- (every non-member of a fetched match, with team_id), so no new match data is needed.
-- The group names some of them "Honorary Trees" by hand: Google Sheets, sheet "Honorary Trees"
-- (source of truth; every sync replaces this table, like nemeses). xuid is NULL while the
-- gamertag could not be found. An honorary who later joins the group keeps the row: the page
-- shows them as "graduated" (their xuid is then in players).
CREATE TABLE honoraries (
    gamertag      text PRIMARY KEY,             -- as written in the sheet
    xuid          bigint,
    alias         text,
    notes         text,
    nominated_by  text,
    nominated_on  date,
    position      integer NOT NULL DEFAULT 0,   -- row order in the sheet
    synced_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX honoraries_xuid ON honoraries (xuid);
