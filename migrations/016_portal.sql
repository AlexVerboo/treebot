-- 016_portal: the gallery manager at /manage (portal.py). Plan: claude/treebot-plan-galeria.md
-- (PR B2, sections 3, 5 and 5b) in the "Trees in space" project.
--
--   portal_logins  login by GroupMe code: the page shows a 6-digit code, the member says
--                  login! <code> / entrar! <code> in the chat, the bot writes their xuid here and
--                  the browser that asked (nonce_hash = sha256 of a secret kept in its signed
--                  cookie) claims it once. Codes live 5 minutes; old rows are deleted on the fly.
--   media_log      every change made in the manager: who, what, the item before and after
--                  (JSON snapshot: fields, Trees, tags). An entry can be undone once. media_id has
--                  no foreign key so the log of a deleted item survives.

CREATE TABLE portal_logins (
    code         text PRIMARY KEY,
    nonce_hash   text NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL,
    xuid         bigint REFERENCES players,
    approved_at  timestamptz,
    used_at      timestamptz
);

CREATE TABLE media_log (
    id         bigserial PRIMARY KEY,
    media_id   bigint NOT NULL,
    xuid       bigint REFERENCES players,
    action     text NOT NULL,          -- edit | bulk | create | delete | undo | tag-merge | tag-rename
    before     jsonb,
    after      jsonb,
    at         timestamptz NOT NULL DEFAULT now(),
    undone_at  timestamptz
);
CREATE INDEX media_log_media ON media_log (media_id, id DESC);
CREATE INDEX media_log_at ON media_log (at DESC);
