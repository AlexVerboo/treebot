-- 006_search_streaks_recaps: search, calendar filters, year view, streaks and the monthly recap.

-- 1) Fuzzy search (typos) with trigrams. Neon ships pg_trgm; it only has to be enabled once.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- rivals has one row per human opponent ever met (tens of thousands), but only the ones whose
-- profile was looked up have a gamertag, and only those can be searched: the indexes are partial
-- (WHERE gamertag IS NOT NULL), so they stay small. The search uses two trigram comparisons, and
-- a GIN index only serves the exact expression it was built on, hence two indexes:
--   * the name lowercase WITHOUT spaces: LIKE '%x%' and similarity (pg_trgm's % operator), so
--     "darklord" finds "Dark Lord";
--   * the name lowercase WITH its spaces: word_similarity (<% operator), which needs the word
--     boundaries, so "towr" finds "Tower Camper" (without spaces it would score far lower).
-- No index on players (a few dozen rows), nemeses (a handful) or map / mode names (a few dozen
-- distinct values): Postgres reads those whole faster than it would walk an index.
CREATE INDEX rivals_gamertag_key_trgm ON rivals
    USING gin (lower(replace(gamertag, ' ', '')) gin_trgm_ops) WHERE gamertag IS NOT NULL;
CREATE INDEX rivals_gamertag_words_trgm ON rivals
    USING gin (lower(gamertag) gin_trgm_ops) WHERE gamertag IS NOT NULL;

-- 2) The group games of each night, one row per match. game_nights only keeps the totals and
-- the recap JSON; the calendar filters (player, rival, map, mode, result) and the rival of the
-- month need every game with the group's team, so they can be answered in SQL:
--   player  -> match_players on (match_id, team_id)   (the squad = members on that team)
--   rival   -> match_rivals  on match_id with another team_id (an encounter)
-- nights.py rewrites a night's rows every time it recomputes that night.
CREATE TABLE night_games (
    night_date  date NOT NULL REFERENCES game_nights ON DELETE CASCADE,
    match_id    uuid NOT NULL REFERENCES matches ON DELETE CASCADE,
    start_time  timestamptz NOT NULL,
    team_id     smallint,                       -- the group's team (most members on it)
    map         text,
    mode        text,
    outcome     text NOT NULL,                  -- 'win' | 'loss' | 'tie' (left = loss, as ggs)
    PRIMARY KEY (night_date, match_id)
);
CREATE INDEX night_games_match ON night_games (match_id);

-- Fill it from the recaps already stored, so the filters work right after the deploy without
-- a backfill. The group's team is the team with the most members (ties: lowest team id), the
-- same rule as nights.group_games.
INSERT INTO night_games (night_date, match_id, start_time, team_id, map, mode, outcome)
SELECT g.night_date, mt.match_id, mt.start_time,
       (SELECT mp.team_id FROM match_players mp WHERE mp.match_id = mt.match_id
        GROUP BY mp.team_id ORDER BY count(*) DESC, mp.team_id LIMIT 1),
       mt.map_name, mt.mode,
       CASE WHEN e->>'outcome' IN ('win', 'tie') THEN e->>'outcome' ELSE 'loss' END
FROM game_nights g
CROSS JOIN LATERAL jsonb_array_elements(g.summary->'matches') AS e
JOIN matches mt ON mt.match_id::text = e->>'match_id'
WHERE g.games > 0 AND g.summary IS NOT NULL
ON CONFLICT DO NOTHING;

-- 3) Streaks and attendance are computed from night_attendance on the fly (a year of history is
-- a few thousand rows), so nothing new is stored for them.

-- 4) Monthly recap: one row per month posted to GroupMe. The row is the lock: monthly_recap.py
-- inserts it first (ON CONFLICT DO NOTHING) and only the run that inserted it posts; if
-- GroupMe fails the row is deleted so the next morning (or a manual run) retries.
CREATE TABLE monthly_recaps (
    month      date PRIMARY KEY,                -- first day of the month
    payload    jsonb NOT NULL,                  -- the numbers
    message    text NOT NULL,                   -- exactly what was posted
    posted_at  timestamptz NOT NULL DEFAULT now()
);
