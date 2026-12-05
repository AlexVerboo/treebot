-- 019_map_art: pictures and blurbs for the Maps & Modes catalog (/maps, maps.py).
--
-- One row per map as the site names it (night_games.map, 'Live Fire'), keyed like the search
-- and the calendar filters: lowercase, no spaces ('livefire'). The ingestion fills it from the
-- Halo Infinite map metadata (discovery_ugc.get_map) of the most played version of that map:
-- the official name and description and its hero picture, stored here as two small WebP files
-- (image 1280 px, thumb 480 px) like the Halo 5 spartans, so the site needs no R2 and no Halo
-- login to show them. Maps without a picture get a drawn one in the browser.
--
--   tries / error   failed downloads; given up after 3 (retried after 7 days).

CREATE TABLE IF NOT EXISTS map_art (
    map_key      text PRIMARY KEY,
    name         text NOT NULL,
    asset_id     uuid,
    version_id   uuid,
    public_name  text,
    description  text,
    image        bytea,
    thumb        bytea,
    width        integer,
    height       integer,
    source_url   text,
    tries        integer NOT NULL DEFAULT 0,
    error        text,
    updated_at   timestamptz NOT NULL DEFAULT now()
);
