-- 013_media: the night gallery (/media; media.py, clips.py). One table for everything the
-- gallery shows: YouTube videos (today only the channel feed), and later the Trees' screenshots
-- (Cloudflare R2), videos sent to GroupMe with upload!/subir! and Xbox captures. Plan:
-- claude/treebot-plan-galeria.md + treebot-galeria-cero-esfuerzo.md in the "Trees in space" project.
--
--   games        the only games the gallery accepts: Halo Infinite, Halo MCC, Halo 5 (fixed list;
--                aliases feed the text parser and Xbox title matching)
--   media        one row per video or image. kind youtube | image | video; source feed | portal |
--                link | groupme | xbox. status: only 'approved' is public; 'hidden' replaces
--                clips.hidden; the others are for the upload / confirm flows (PR B1/X).
--                night_locked / game_locked = a person chose it, the feed relink never changes it.
--   media_players who is in it. origin text = gamertag in the title/description (recomputed by
--                the relink), mention = @mention in GroupMe, portal = set by a person, night =
--                suggested from the night's attendance (recomputed).
--   tags / media_tags  free tags (#clutch, #fail...). added_by NULL = taken from the text
--                (recomputed by the relink); otherwise a person added it.
--   moments      several POVs of the same play (two Trees clipped it). media.moment_id groups
--                them; pov_xuid = whose screen; is_primary = the view that opens first.
--
-- The rows of clips / clip_players (012) are copied here. Those tables are left as they were
-- (nothing writes to them any more) and will be dropped in a later migration.

CREATE TABLE games (
    slug        text PRIMARY KEY,
    name        text NOT NULL,
    name_es     text NOT NULL,
    short       text NOT NULL,
    aliases     text[] NOT NULL DEFAULT '{}',   -- lower case, accents removed, spaces kept
    position    smallint NOT NULL
);
INSERT INTO games (slug, name, name_es, short, aliases, position) VALUES
  ('halo-infinite', 'Halo Infinite', 'Halo Infinite', 'Infinite',
   '{halo infinite,infinite,hi}', 1),
  ('halo-mcc', 'Halo: The Master Chief Collection', 'Halo: la colección Jefe Maestro', 'MCC',
   '{halo mcc,mcc,master chief collection,the master chief collection,coleccion jefe maestro,la coleccion jefe maestro}', 2),
  ('halo-5', 'Halo 5: Guardians', 'Halo 5: Guardians', 'Halo 5',
   '{halo 5,halo5,h5,halo 5 guardians}', 3);

CREATE TABLE moments (
    id          bigserial PRIMARY KEY,
    night_date  date,
    match_id    uuid,                              -- Infinite match, when known
    start_at    timestamptz,
    end_at      timestamptz,
    title       text,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE media (
    id                  bigserial PRIMARY KEY,
    kind                text NOT NULL CHECK (kind IN ('youtube', 'image', 'video')),
    source              text NOT NULL CHECK (source IN ('feed', 'portal', 'link', 'groupme', 'xbox')),
    video_id            text UNIQUE,               -- YouTube id
    r2_key              text,                      -- image in Cloudflare R2
    thumb_key           text,
    source_url          text,                      -- GroupMe / Xbox video
    preview_url         text,
    groupme_message_id  text,
    groupme_attachment  smallint,
    xbox_clip_id        text UNIQUE,
    width               integer,
    height              integer,
    duration_s          numeric(8, 2),
    title               text NOT NULL DEFAULT '',
    description         text NOT NULL DEFAULT '',
    notes               text NOT NULL DEFAULT '',
    notes_public        boolean NOT NULL DEFAULT false,
    thumbnail_url       text,
    game                text REFERENCES games,
    game_locked         boolean NOT NULL DEFAULT false,
    captured_at         timestamptz,               -- when it happened (Xbox dateRecorded, EXIF...)
    published_at        timestamptz,               -- YouTube publication / message time
    night_date          date,
    night_locked        boolean NOT NULL DEFAULT false,
    match_id            uuid,
    moment_id           bigint REFERENCES moments ON DELETE SET NULL,
    pov_xuid            bigint REFERENCES players,
    is_primary          boolean NOT NULL DEFAULT true,
    status              text NOT NULL DEFAULT 'approved'
                        CHECK (status IN ('approved', 'hidden', 'awaiting_confirm', 'expired',
                                          'cancelled', 'xbox_new', 'uploading', 'failed')),
    uploaded_by         bigint REFERENCES players,
    lang                text CHECK (lang IN ('en', 'es')),
    confirm_code        text,
    confirm_prompt_id   text,
    confirm_expires_at  timestamptz,
    reminded_at         timestamptz,
    added_at            timestamptz NOT NULL DEFAULT now(),
    announced_at        timestamptz,
    updated_at          timestamptz NOT NULL DEFAULT now(),
    updated_by          bigint REFERENCES players,
    UNIQUE (groupme_message_id, groupme_attachment)
);
CREATE INDEX media_published ON media (coalesce(captured_at, published_at) DESC);
CREATE INDEX media_night ON media (night_date) WHERE night_date IS NOT NULL;
CREATE INDEX media_status ON media (status);

CREATE TABLE media_players (
    media_id  bigint NOT NULL REFERENCES media ON DELETE CASCADE,
    xuid      bigint NOT NULL REFERENCES players,
    origin    text NOT NULL DEFAULT 'text' CHECK (origin IN ('text', 'mention', 'portal', 'night')),
    PRIMARY KEY (media_id, xuid)
);
CREATE INDEX media_players_xuid ON media_players (xuid);

CREATE TABLE tags (
    id      serial PRIMARY KEY,
    slug    text NOT NULL UNIQUE,                  -- lower case, no '#', no spaces
    name    text NOT NULL                          -- as first written
);

CREATE TABLE media_tags (
    media_id  bigint NOT NULL REFERENCES media ON DELETE CASCADE,
    tag_id    integer NOT NULL REFERENCES tags ON DELETE CASCADE,
    added_by  bigint REFERENCES players,           -- NULL = from the title/description
    PRIMARY KEY (media_id, tag_id)
);
CREATE INDEX media_tags_tag ON media_tags (tag_id);

-- Copy the YouTube clips (012) into the gallery
INSERT INTO media (kind, source, video_id, title, description, thumbnail_url, published_at,
                   captured_at, night_date, status, added_at, announced_at, updated_at)
SELECT 'youtube', 'feed', video_id, title, description, thumbnail_url, published_at,
       NULL, night_date, CASE WHEN hidden THEN 'hidden' ELSE 'approved' END,
       added_at, announced_at, updated_at
FROM clips;

INSERT INTO media_players (media_id, xuid, origin)
SELECT m.id, cp.xuid, 'text'
FROM clip_players cp JOIN media m ON m.video_id = cp.video_id;
