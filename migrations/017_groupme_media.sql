-- 017_groupme_media: photos and videos seen in the GroupMe chat, so `upload!` / `subir!` sent as a
-- REPLY to an earlier photo or video can find it (uploads.py). GroupMe's reply attachment only
-- carries reply_id (the id of the message answered), and the bot cannot read the chat history,
-- so the webhook keeps every message with a photo or video for 30 days (then deletes it).
-- Only what GroupMe already sent to the bot: message id, sender, time, text and attachments.

CREATE TABLE groupme_media (
    message_id   text PRIMARY KEY,
    sender_id    text NOT NULL,
    sender_name  text NOT NULL DEFAULT '',
    created_at   timestamptz NOT NULL,
    text         text NOT NULL DEFAULT '',
    attachments  jsonb NOT NULL,
    seen_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX groupme_media_created ON groupme_media (created_at);
