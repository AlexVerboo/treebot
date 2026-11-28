-- 003_gamerpics: each member's Xbox gamerpic for the Members page and the player page.
-- ingest.py refreshes it from Halo's profile service on every run (one request per 50 members).
-- NULL = not fetched yet: the site shows the gamertag's initials instead.

ALTER TABLE players ADD COLUMN gamerpic text;
ALTER TABLE players ADD COLUMN gamerpic_at timestamptz;
