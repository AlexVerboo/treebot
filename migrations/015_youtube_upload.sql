-- 015_youtube_upload: the confirmed GroupMe videos go to the Trees In Space YouTube channel
-- (yt_upload.py, workflow "Upload to YouTube"; behind the repository variable
-- YOUTUBE_AUTO_UPLOAD). Plan: claude/treebot-prompt-galeria.md (PR C) in the "Trees in space"
-- project.
--
--   yt_attempts     how many times the upload was tried (gives up after YT_MAX_ATTEMPTS)
--   yt_error        last error, short; 'private:<video id>' when YouTube forced the video to
--                   private (unaudited API project), which also stops every upload until an
--                   admin clears the lock (python yt_upload.py unlock)
--   yt_uploaded_at  when it reached the channel; the row then becomes kind 'youtube' with its
--                   video_id, and the GroupMe link stays in source_url

ALTER TABLE media ADD COLUMN IF NOT EXISTS yt_attempts smallint NOT NULL DEFAULT 0;
ALTER TABLE media ADD COLUMN IF NOT EXISTS yt_error text;
ALTER TABLE media ADD COLUMN IF NOT EXISTS yt_uploaded_at timestamptz;

CREATE INDEX IF NOT EXISTS media_yt_pending ON media (id)
    WHERE kind = 'video' AND status = 'approved' AND video_id IS NULL;
