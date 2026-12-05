-- 018_xbox_clips: the Trees' Halo clips come straight from Xbox (xbox_clips.py, workflow
-- "Xbox clips"). Plan: claude/treebot-galeria-cero-esfuerzo.md in the "Trees in space" project.
--
--   players.autoclips  what the bot does with this Tree's Halo clips (autoclips! in GroupMe):
--                      auto = clips inside a group game go to the channel with no question;
--                      ask  = (default) they are offered in the morning post, confirm! <code>;
--                      off  = the bot never looks at their clips.
--   media.xbox_title_id the Xbox title of the clip (Halo Infinite / MCC / Halo 5)
--   media.xbox_flag     why a clip is kept only in the manager and never offered or published
--                       on its own: short (< 6 s, probably an accident), outside (not during a
--                       group game / night), dup (the same Tree clipped the same moment twice:
--                       the longest one is kept)
--   media.xbox_seen_at  last time the Xbox listing still had the clip (Xbox deletes them after
--                       90 days; the download link of a run only lasts ~1 hour)
--
-- Xbox rows: kind 'video', source 'xbox', source_url always NULL (the link expires). Statuses:
--   xbox_new          flagged: only in the manager
--   awaiting_confirm  offered to its owner (confirm! <code> / cancel! <code>)
--   uploading         approved, waiting for the copy to YouTube (not public yet)
--   approved          on the channel (kind 'youtube', video_id)
--   failed            the copy gave up or Xbox deleted the clip first

ALTER TABLE players ADD COLUMN IF NOT EXISTS autoclips text NOT NULL DEFAULT 'ask'
    CHECK (autoclips IN ('auto', 'ask', 'off'));

ALTER TABLE media ADD COLUMN IF NOT EXISTS xbox_title_id text;
ALTER TABLE media ADD COLUMN IF NOT EXISTS xbox_flag text
    CHECK (xbox_flag IN ('short', 'outside', 'dup'));
ALTER TABLE media ADD COLUMN IF NOT EXISTS xbox_seen_at timestamptz;

CREATE INDEX IF NOT EXISTS media_xbox_owner ON media (pov_xuid, captured_at)
    WHERE source = 'xbox';
