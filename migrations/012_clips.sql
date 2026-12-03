-- 012_clips: the group's YouTube clips (/clips; clips.py).
--   clips          one row per video of the channel in YOUTUBE_CHANNEL_ID, read from its RSS feed
--                  (latest 15 videos, no API key). Rows are never deleted: a video that leaves the
--                  feed while newer than its oldest entry (made private or deleted) gets
--                  hidden = true, and comes back if it reappears. hidden can also be set by hand.
--     night_date   the game night of the clip ("#night 2026-11-27" in the description wins,
--                  else the night it was published in, or the one before); NULL when that date
--                  had no group games. Recomputed from the stored text after every sync.
--     added_at     when the bot first saw it; announced_at = mentioned in a ggs / 6 am recap.
--   clip_players   members named in the title or description (gamertag, spaces and case ignored).
CREATE TABLE clips (
    video_id       text PRIMARY KEY,
    title          text NOT NULL,
    description    text NOT NULL DEFAULT '',
    published_at   timestamptz NOT NULL,
    thumbnail_url  text,
    night_date     date,
    hidden         boolean NOT NULL DEFAULT false,
    added_at       timestamptz NOT NULL DEFAULT now(),
    announced_at   timestamptz,
    updated_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX clips_published ON clips (published_at DESC);
CREATE INDEX clips_night ON clips (night_date) WHERE night_date IS NOT NULL;

CREATE TABLE clip_players (
    video_id  text NOT NULL REFERENCES clips ON DELETE CASCADE,
    xuid      bigint NOT NULL REFERENCES players,
    PRIMARY KEY (video_id, xuid)
);
CREATE INDEX clip_players_xuid ON clip_players (xuid);
