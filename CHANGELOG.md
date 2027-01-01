# Changelog

## 2.0.0 (in development)

### Lighter still: fit Neon's Free plan (1 Jan 2027)
- **Fix**: robots.txt, gallery pictures, /faq and the other light pages started the "did the data change?" check, which woke the database up. They no longer do.
- **Light renewals** (`still.py`): after a job or an upload only what a new night changes is renewed (front pages, this month, the last 3 nights and the Trees who played them). Maps & Modes, Roots, Blacklist, Halo 5, MCC, Wrapped, the year calendars and the other Trees' pages are renewed once a day, after closing, and after a deploy.

### Site opening hours and robots.txt: let Neon sleep (1 Jan 2027)
- Why: measured on 25-31 Dec, the database was awake almost all day (~5.2 CU-hours and ~0.34 GB a day, or ~161 CU-hours and ~10 GB a month; the Free plan allows 100 and 5). Any page visit wakes it, and the site had no robots.txt.
- **Opening hours** (`site_hours.py`): 6 pm - 3 am Mexico City (`SITE_HOURS=18-03`, `off` = always open). Outside them, pages show a **saved copy** (`still.py`) with a strip that says when it was made and a "Wake the site" button that opens the live site to that browser for an hour.
- **Saved copies, all day** (`still.py`, "publish on write"): visitors read a saved copy of each page instead of the database, also during opening hours. The copies are renewed when something is written: every GitHub job ends with `publish.py` (signed `POST /publish`), and gallery edits and bot uploads ask for it too; also once a day after closing and after a deploy. If nothing changed, one tiny query is all it costs. Covers the front pages, every Tree's page and Wrapped, the calendar (this month, last month, this year and last year) and those months' nights, plus older nights somebody opened. Kept in memory and in the private R2 bucket (`still/`). Outside opening hours a strip says it is a saved copy.
- Live, with the database: search, calendar filters, pages with no copy, logged-in Trees and whoever pressed "Wake the site". Edits made by hand in the Google Sheet show after the 00:17 job.
- **CDN ready**: copies carry cache headers for Cloudflare (Free plan); the steps to turn it on are in `docs/cdn.md`.
- **Wrapped 2026 archived**: on Jan 1 `/wrapped` switched by itself to an empty 2027. The year now follows `WRAPPED_REVEAL`, and a finished Wrapped is computed once, kept in R2 (`archive/wrapped-2026.json.gz`) and never reads the database again.
- GroupMe commands, the scheduled jobs, /health, the gallery manager, /status and logged-in Trees work at any time.
- **robots.txt**: crawlers stay out of nights, players, the calendar, the gallery and the API.
- The "did the data change?" check runs every 15 minutes at most (was 5), so new data can take up to 15 minutes to show.
- **Ingest matches**: the 22:47 cron, which GitHub starts hours late, is skipped when the 02:47 run already happened.

### Videos sent to GroupMe are no longer offered as clips (16 Dec 2026)
- Why: the "🎬 Halo clip? Ready to add it to TreesTV [K7]" line after every video someone posts in the chat was unwanted noise.
- Spotting is now **off by default** (`uploads.spotting_enabled`): a video with no command gets no answer from the bot. `upload!` / `subir!` and the Xbox clips (`autoclips!`) work as before.
- `CLIP_SPOTTING=1` in Render turns it back on.

### /night with a date that cannot be read answers 404 (14 Dec 2026)
- Why: Google Search Console flagged `https://treesinspace.net/night/${esc(N.date)}` as "blocked due to another 4xx issue". It is not a real page: Googlebot read that string out of the inline `<script>` of `templates/home.html` (the "see the night →" link) and opened it, and the page answered 400.
- `/night/<day>` now answers **404** when the date cannot be read, still showing "That is not a date I understand…". The MCC / Halo 5 redirects are unchanged (they only run for real dates).
- `/api/night/<day>` keeps answering **400** with its JSON error.

### Shorter GroupMe recap; long bot messages no longer cut mid-word; quieter clips alerts (12 Dec 2026)
- Why: the 11 Dec ggs recap (10 games plus every block) went past GroupMe's 1000 characters and the bot sliced it every 990 characters, so it arrived as two messages cut in the middle of "objective". The same night a single 503 from YouTube's feed sent a "Clips sync failed" alert at 1:47 am.
- **Compact recap** (`nights.format_recap`, ggs and 6 am): title `GGs — Fri Dec 11 · 10 games · 5W-4L-1T`; games as `CTF · Kusini Bay 0-3` (Capture the Flag → CTF, the "Assault:" prefix dropped; the site keeps the full names); leaders without "Most/Best" and "/game" (`🔥 Kills: Hidan MX 24.3`); the Objective leaders in one line; shorter awards (`awards.recap_award_lines`: MVP, Improved, Obj MVP, 👯 Duo; the awards' own post keeps the long wording); Most Wanted as `🎯 Most Wanted: ... +1 more` (no second link). The 11 Dec night is ~800 characters now.
- **No more mid-word cuts** (`groupme_text.split_message`): every bot post (bot replies, ggs, 6 am, awards, monthly recap) that is still too long is split at a blank line between blocks, then at a line break, then at a space.
- **Clips feed hiccups**: the feed is retried after 5 s and 20 s (only 5xx/404/429, timeouts and connection errors). A passing hiccup alerts #bot-alerts only after `CLIPS_ALERT_AFTER` runs in a row (default 3); real errors (bad XML, other 4xx, database) still alert right away. Migration **022_job_health** keeps the count of consecutive failures (reset by a good run).

### Neon network transfer: lighter year reads for Most Wanted and Wingmen (10 Dec 2026)
- Why: after the 8 Dec changes the project still moved ~0.27 GB a day from Neon (~8 GB a month; the Free plan allows 5). Measured on production: every night refresh read a year of games twice (Most Wanted, then Wingmen), ~5.3 MB of match JSON plus ~35k rival rows each time, although only the group games are used.
- `db.matches_since` sends compact JSON arrays (no repeated key names) and reads the gamertags once; the result is the same dicts as before (tested against the old query). New `min_squad`: only matches where that many members played on one team leave Postgres (2,275 of 9,239 games in the last year), so Most Wanted and Wingmen read ~1 MB of matches instead of ~5.3 MB.
- `db.rival_rows` sends one row per match with its rivals as arrays (the match id once, not once per rival); same output.
- Most Wanted and Wingmen share that year read (`most_wanted.group_games_with_rivals`, kept 2 minutes), so a night refresh reads it once instead of twice.
- A night ingestion that saved no match skips the Most Wanted / Wingmen rebuild when both snapshots are younger than `WANTED_FRESH_HOURS` (default 12).

### Database backup to R2: plan B when Neon stops (8 Dec 2026)
- New workflow **"Database backup"** (`backup.py`): every Sunday 11:23 Mexico City a compressed `pg_dump` of production goes to a **private** Cloudflare R2 bucket (`R2_BACKUP_BUCKET`, default `treebot-backups`): `latest.dump`, the last four weeks (`slot-0..3.dump`) and `latest.json`. Each copy reads the database once (~0.3 GB of transfer).
- **Restore** (same workflow, action=restore): loads a copy into the database in the secret `NEON_RESTORE_URL` (a new Neon project or branch). Steps in the docstring of `backup.py`.
- Secrets: `R2_ACCOUNT_ID`, `R2_BACKUP_ACCESS_KEY_ID`, `R2_BACKUP_SECRET_ACCESS_KEY` (R2 token limited to the backup bucket), `NEON_RESTORE_URL` (only to restore).

### Neon network transfer: fit the Free plan again (8 Dec 2026)
- Why: Neon's Free plan allows 5 GB of network transfer (egress) a month and the project used 5.53 GB by Dec 8 (the full-history blocks of Dec 2-3 and the Database backfills, on top of the daily jobs and the site). Neon suspended the database until Jan 1: ingestion and the database pages failed.
- **Site caches last until the data changes** (`sitecache.py`): every page cache now lasts `SITE_CACHE_TTL` (6 h). At most every `SITE_CACHE_CHECK` (5 min), and only when someone opens a page (never on /health or static files), one tiny query (`pg_stat_user_tables`) tells whether any data table was written; if so all page caches are cleared, so new games, clips and snapshots still show up within minutes. `SITE_CACHE_TTL=0` goes back to each page's own short TTL.
- **Wingmen from a snapshot**: the night ingestion stores the /wingmen page (`site_snapshots['wingmen']`, like Most Wanted) instead of reading a year of group games and their rivals every 10 minutes the page is visited.
- **Pictures stored in Neon** (Halo 5 spartans/emblems, map art) are kept in memory after the first read (`IMG_CACHE_MB`, default 40).
- **Ingest matches**: the late 02:47 / 06:00 GitHub crons are skipped (guard job) when the bot's own run already happened, so the night does not read Most Wanted / Wingmen twice.
- **Usage alerts** (`neon_usage.py`, first step of every ingestion, works even while Neon is suspended): reads the project's network transfer and compute from the Neon API and alerts #bot-alerts at 50, 75 and 90 % of the Free limits (once per step per month). Needs the GitHub secret `NEON_API_KEY` (optional `NEON_PROJECT_ID`, `NEON_TRANSFER_LIMIT_GB`, `NEON_COMPUTE_LIMIT_CUH`).
- Heavy one-off jobs (full history, Database backfills, Claude Code sessions on production) spend the same allowance: run them on the dev branch or early in the month.

### TreesTV: clips from /manage no longer show a blank picture (7 Dec 2026)
- Bug: a clip uploaded from /manage takes its picture from a frame the phone grabs before sending; when the browser could not grab it (often iPhone Safari or .mov/HEVC files) the clip had no picture (a broken image on /media, the player and night pages, a black box in /manage and on /maps) until YouTube made its own.
- The frame grab is sturdier: the video goes into the page off-screen (iPhone needs it), seeks after its data has loaded, draws on the next decoded frame and discards an all-black frame.
- When a video still has no picture, the card shows the clip's own first frame (`<video preload="metadata">`, `#t=0.5`) instead: /media, player and night pages, /manage (list and editor) and /maps. Fixes the clips already uploaded with no migration; YouTube's thumbnail replaces it as before once the upload ends.

### Halo 5 days on the calendar, like MCC (7 Dec 2026)
- **/calendar**: Halo 5 group days (2+ Halo 5-era Trees in the same match, as in Roots) in **blue**, month and year views, same intensity steps; badges (H5 / MCC) when a day has more than one game; navigation reaches back to Halo 5's launch (Oct 2015). Halo 5 counts days (the history has no time of day).
- A blue day opens /roots/h5/<date> (which now links back to the calendar). /night/<date> mentions the Halo 5 day of the same date, and redirects there when there was no Infinite or MCC night.
- The Roots Halo 5 snapshot now carries every group day (`calendar_days`, era and later). New Database task **`roots-h5-snapshot`** (`python roots_h5.py`) rebuilds it without recomputing Tree since; `tree-since` rebuilds it too.

### Roots: every game together, MCC included (7 Dec 2026)
- MCC nights join Halo 5 and Infinite in the same "Year by year" list instead of their own section: each year's bar splits its group games three ways (Halo 5 blue, Infinite green, MCC purple), the month strip splits by game, and the record, splits and the hero tiles count all three.
- "Days per Tree" adds each Tree's MCC nights per year (`roots.nights_by_tree` in the MCC snapshot). The MCC milestones stay.
- Needs the MCC snapshot rebuilt once (Database → `mcc-snapshot`) for the per-Tree MCC nights.

### Halo: MCC v1: MCC nights, /mcc, the calendar and Roots (7 Dec 2026)
- **MCC night** (decided 7 Dec): 2+ Trees in the same MCC game. Waypoint gives no match id, so a group game is the same game (haloTitleId) started by 2+ Trees within 10 s; the night is 16:00-10:00 Mexico City, as for Infinite. W = every Tree won, L = none did, 🕵️ split = some won and some did not (opposite teams or free-for-all), kept out of the record.
- `mcc_site.py` builds everything from `mcc_matches` into one snapshot (`site_snapshots['mcc']`): after every ingestion with new MCC games (or when there is none yet), and with Database → **`mcc-snapshot`**. No migration.
- **/mcc** (+ /api/mcc): MCC archive in its own look, linked from a home card: first night, nights, group games, record, hall of fame, a card per Tree (MCC nights with the group, games, win %, K/D, kills, headshots and medals per game, favorite game), every night and the games we play.
- **/mcc/night/<date>** (+ /api): who came, record, and each game with every Tree's K-D-A and score.
- **/calendar**: MCC nights in purple (month and year views, same intensity steps); a day with both shows an MCC badge; the calendar now goes back to the first MCC night. /night/<date> links to the MCC night of the same date, and redirects to it when there was no Infinite night.
- **/roots**: a "Halo: MCC nights" section (years with their month strip, record) and the first / biggest MCC night as milestones.
- Infinite-only features (ggs, awards, the 6 am recap, Wrapped) do not change. Old nights can miss Trees: Waypoint only keeps each player's last ~100 MCC games. Map and mode names are still numbers.

### howto!: picture guide to send clips to TreesTV (6 Dec 2026)
- **howto!** in GroupMe (also `howto! upload` / `videos` / `clips`) shows an infographic on how to put a clip on TreesTV: `iam!` once, share from the Xbox app to GroupMe, send it (reply **ok**) or type `upload!` with details, `confirm!` / `cancel!`, where it shows up. Listed in `menu!`.
- New page **/howto** (and /howto/upload) with the picture and a preview card (og:image), so the link in GroupMe shows it.
- GroupMe only shows bot pictures hosted on i.groupme.com: set `HOWTO_UPLOAD_IMAGE` in Render to that URL and the bot posts the picture itself; without it, it sends the link.
- The picture is `static/howto/upload.png`, made from `howto_art/upload.html` with `python make_howto.py`. `howto.py`, `tests/test_howto.py`.

### One name per map and Assault by name across the site (6 Dec 2026)
- Stored games use the base map ("Thunderhead Assault", "Deadlock Sentry Defense" → Thunderhead, Deadlock) and the Assault name instead of "Minigame" (`ingest.stored_mode`), so night pages, player pages, calendar, search and Wrapped match the catalog and the records.
- Migration 021 renames the stored matches and night_games; `shenanigans-backfill` also names the Assault games whose variant it fills in. Run `nights-backfill` to refresh the saved night summaries.

### Maps & Modes: one card per map, Assault by its name (6 Dec 2026)
- Mode versions of a map count as the map: "Thunderhead Assault", "Fortitude Assault", "Deadlock Sentry Defense"... join Thunderhead, Fortitude, Deadlock (`maps.base_map`), media and night counts included.
- Assault games stop showing as "Minigame": the catalog names them **Assault: Multibomb / Single Bomb / Neutral Bomb** (same as the records, so each card shows its Assault records) and counts them by their playlist size (12v12 / 8v8) instead of "Other". Other minigames stay as they were.

### Assault records: Multibomb, Single Bomb, Neutral Bomb (6 Dec 2026)
- Halo files Assault under "Minigame"; the game variant says which one. `records_updater.assault_mode()` names them **Assault: Multibomb** (`Assault:Multi-Bomb BTB`), **Assault: Single Bomb** (`Assault:One Bomb ...`) and **Assault: Neutral Bomb**; ranked and legacy variants are not records, and other minigames (Sentry Defense, Invasion, Husky Raid...) stay out as before.
- Ranked by time (fastest win), written like One Flag ("3-0 / 2:45"). Big Team → Best Times, Squad Battle → Squad Battle Best Times. Map names drop "Assault" ("Fortitude Assault" → Fortitude).
- Database → `assault-records` fills them from the stored history (no Halo calls; safe to run again). `assault-probe` (read only) reports how the bomb modes are stored. The `shenanigans-backfill` now also fetches the variant name of Minigame wins stored without it.

### Objective shout-outs in ggs + 🛡️ Objective MVP (5 Dec 2026)
- **🎯 Objective** block in the ggs / 6 am recap and on the night page, right after the leaders: 🚩 most flag caps, 🏴 steals, ↩️ returns, ☠️ skull time, 🏰 zone caps, ⏱️ zone time, 🌱 seeds scored, 🥷 seeds stolen, 📡 extractions. Only the modes played that night; average per game **of that mode**, among the Trees who played at least half of that mode's group games, and only when the best value is above 0. 💀 Most deaths stays.
- **🛡️ Objective MVP** in the Night awards (recap, night page, home page): most objective points per objective game (caps 3, steals / returns / carrier kills 1, zone caps 2, 1 per 30 s of flag / skull / zone time, seeds 2, extractions 3...). Needs `AWARDS_MIN_OBJ_GAMES` (2) or half the night's objective games; not given to the 👑 MVP when someone else qualifies. Shown with its top 3 highlights ("4 caps, 2 returns, 1:15 flag time").
- Reads `match_players.mode_stats`, stored since day 1: no migration and no new Halo calls. `db.matches_since(..., with_mode_stats=True)` only for nights and awards. Nights saved before this get the block after the next recompute (Database → `nights-backfill`). `objective.py`, `tests/test_objective.py`.

### TreesTV: videos sent without upload! and Xbox twins (5 Dec 2026)
- **Spotting:** a video sent to the chat with no command (e.g. shared from the Xbox app on the phone) gets one short line from the bot: "🎬 Halo clip? Ready to add it to TreesTV [K7]", filled in like a bare `upload!` (night, Infinite match and its Trees; the text, without links, is the title; "mcc" / "halo 5" in it set the game). Reply **ok** (or `confirm!`) to publish; ignored, it expires in 24 h and is never reminded in the recap. Only videos, only Trees (`iam!`), never with `autoclips! off`; `CLIP_SPOTTING=0` turns it off. `upload!` as a reply to a spotted video replaces the offer.
- **Xbox twins:** a Tree's video sent to GroupMe within `XBOX_TWIN_HOURS` (36) of exactly one of their Xbox clips (offered, going up or on the channel) is treated as the same clip: a spotted one is left alone, `upload!` answers that it already came from Xbox (or, if the Xbox clip was only offered, takes its place and withdraws the offer). The other way round, an Xbox clip of a Tree who already sent one video through GroupMe or the portal in that window is flagged `dup` (manager only).
- `uploads.py`, `xbox_clips._shared_check`, `db.xbox_shared_twin()` / `shared_twin_of_clip()` / `drop_pending_upload()`. No migration.
### Maps & Modes by team size + favorites on the home page (5 Dec 2026)
- **Team size** on `/maps` and `/modes`: a filter **All · 4v4 · 8v8 · 12v12 · Other** (`?size=12v12`) that recounts every card and sheet (record, modes / maps, Trees, records) for that size; with "All" each card shows the sizes it was played in. A game's size (`maps.team_size`) comes from its playlist (Big Team / Heavies → 12v12, Squad Battle → 8v8, Quick Play / Arena → 4v4; FFA, Doubles, Infection, Firefight → Other) or, in customs, from its roster (members + rivals: biggest of two teams, 3–5 → 4v4, 6–10 → 8v8, 11+ → 12v12).
- **Records joins Maps & Modes**: `/records` is now the third tab of the same page (Maps · Modes · Records), with Big Team (12v12) · Squad Battle (8v8) · Heavies as a second toggle, the same map / mode / best-good filters, and each record shown with its map's picture or drawn art and its mode icon (tap it for the map's sheet). The Records tab works without the database and the Maps / Modes tabs without the sheet. The old `templates/index.html` was removed.
- **⭐ Our favorites** on the home page, third section (after the last night): the 3 most played maps and the 3 most played modes with their picture or drawn art, games, win % and sizes; each opens its sheet in the catalog. The drawn art and mode icons moved to `static/maps-art.js`, shared by both pages.

### Maps & Modes catalog (5 Dec 2026)
- **`/maps`** and **`/modes`** (+ `/api/maps`): one page, two tabs, a card per map and per mode the group has played together (group games, the same ones as the calendar): games, record, win % bar and last night. Sort by most played, win %, recent or A–Z, and a quick find box.
- Tap a card for its sheet (deep link `/maps#live-fire`): Halo's description of the map, games / record / win % / nights / hours / last played, the modes played on that map (or the maps of that mode), each linking to its nights in the calendar, the **Regulars** and the **Best K/D** (5+ games), the sheet's records and up to 6 clips and captures from TreesTV recorded on that map.
- **Pictures:** every ingestion asks Halo for the metadata of the most played version of each map still without one and keeps its hero picture as two small WebP files in the database (`map_art`, migration **`019_map_art`**; served from `/maps/img/<map>.webp`). Maps without a picture (forge maps without one, or before the first run) get a **drawn tactical map** (contour lines, the two bases, a zone), the same every time. Each mode has its own **drawn icon** and color.
- Home page card **🗺️ Maps & Modes**. `maps.py`, `tests/test_maps.py`. Pillow added to `requirements-updater.txt`.

### Trees Wrapped 2026 (5 Dec 2026)
- **`/wrapped`**: the group's year in Halo as tap-through stories made for phones (tap right / →, left / ←): nights, games and hours together, the record, best and longest night, game of the year, top maps and favorite mode, Iron Tree, longest streak and most MVPs, rival of the year, new Trees, TreesTV numbers and the 69 wins. Ends with a picker of every Tree.
- **`/wrapped/<gamertag>`**: one story per Tree with 3+ nights (`WRAPPED_MIN_NIGHTS`): nights (and their rank), record, kills/assists/deaths/K/D and best game, MVPs, **their wingman** (most games on the same team), favorite and best map, clips they're in, a **title of the year** (Iron Tree, The Slayer, Team Player, The Survivor, Lucky Charm, Sharpshooter, Spree Machine, Damage Dealer, Map Explorer, Night Owl, MVP Magnet, Body Count: the stat where they rank best, one Tree per title while titles last) and a summary card to screenshot or share.
- The narrator plays "Spectacular 2026" on the first tap and each Tree's name callout on their story (muteable).
- **Reveal:** hidden until `WRAPPED_REVEAL` (default **Dec 18 2026, 8 pm Mexico City**); before that admins logged in at `/manage` see the full preview with a banner and everybody else a countdown. Data: group games of Jan 1 – Dec 17; from 6 am after the reveal night it grows up to Dec 31 (the reveal night is included as the finale).
- **`wrapped!`** in GroupMe: the sender's story (via `iam!`) once it is out; a home page card and the `menu!` line appear at the reveal.
- `wrapped.py`, `db.wrapped_rows()` / `wrapped_media()` / `first_nights()`, `tests/test_wrapped.py`. No migration.

### Status page for admins (5 Dec 2026)
- **`/status`** (admins, login at `/manage`): one light per check with a hint of what to do: `GH_DISPATCH_TOKEN` valid and days until it expires, last run of every workflow (the scheduled ones turn red after 14–26 h without a good run), Neon and the last ingestion (= the Halo login), full history, YouTube queue and forced-private lock, gallery counts, Render variables (names only). `docs/secrets.md`: where every secret lives and how to renew the ones that expire.

### Upload clips from /manage (4 Dec 2026)
- **＋ Add** in the gallery manager now takes **video clips** too (MP4, MOV, M4V, WebM, MKV; up to `PORTAL_VIDEO_MAX_MB`, 1024): same picker and assistant as the captures (night, match, Trees, game, #tags). The phone makes a poster frame and sends the clip **straight to R2** with a presigned URL (3 h) with a progress bar: it never passes through Render (little memory, 60 s limit).
- The item is published at once (playing from R2) and the site starts the **Upload to YouTube** workflow right away (`GH_DISPATCH_TOKEN`; otherwise its next run, within 6 h). The job downloads it with a 7-day signed link, like a GroupMe video; once on YouTube the site deletes the R2 copy and poster (at most every 10 minutes when /manage is open) and renews the link of videos still waiting after 5 days.
- `r2.presign()` / `r2.signed_url()` (query-string SigV4, checked with AWS's own example) and `r2.head()`.
- **One manual step:** a CORS rule on the R2 bucket so the browser may upload to it: `docs/r2-cors.md` (JSON to paste in Cloudflare). Pictures don't need it.

### TreesTV in the top bar (4 Dec 2026)
- The gallery is now **TreesTV** and has its own link in the top bar: **Members, Calendar, Roles, TreesTV** (`/media`; it stays highlighted on `/manage` too). The `/media` page title and the home page card say TreesTV.

### Halo clips straight from Xbox (5 Dec 2026)
- **[`xbox_clips.py`](xbox_clips.py)**, workflow **Xbox clips** (4 runs a day, before the 6 am post, + by hand with a dry run): lists every Tree's recent Xbox clips with the bot's Xbox account (the token the Halo workflows already get) and keeps **only Halo** (Infinite, MCC, Halo 5, any language); everything else is never stored or mentioned.
- **No typing at all:** each clip gets its night, the group match it was recorded in for Infinite (map, mode, score; the recording must touch [match start − 1 min, match end + 3 min]) and that match's Trees, or for MCC / Halo 5 the night and its Trees; title like "Breaker · CTF · Nov 27" (or the name the Tree gave it on Xbox).
- **Accidents and doubles stay out:** clips shorter than 6 s, recorded outside a group game (or a night with games for MCC / H5), or the same Tree clipping the same play twice / in a burst (the longest stays) only show in `/manage`. An Infinite clip flagged "outside" because the night's games were not stored yet is matched again in later runs.
- **Several POVs:** clips of different Trees that overlap the same play of the same match share a **moment** (`moments`, `media.moment_id`); the longest view is the primary one.
- **Each Tree chooses, in GroupMe:** **`autoclips! on`** (their clips inside group games go up on their own), **`autoclips! ask`** (default: the morning post offers them: `🎮 Halo clips from Xbox: Sinova ×2 [K7] …` → **`confirm! K7`**, `confirm! K7 1,3` for some, `cancel! K7`), **`autoclips! off`** (the bot never looks). Spanish: `autoclips! sí | preguntar | no`, `confirmar!` / `cancelar!`. Offers expire after `XBOX_CONFIRM_HOURS` (72); the manager can still publish them.
- **Copy to the channel in the same run:** Xbox's download link lasts ~1 hour, so the run that lists the clips also downloads the approved ones (exact URL, no re-encoding) and uploads them with `yt_upload.py` (same credentials, lock and quota; `XBOX_MAX_UPLOADS`, 3 per run). Until they are on YouTube they are not public; then the next recap announces them. A clip Xbox deleted first is marked failed with an alert.
- **Manager:** publishing an Xbox clip queues the copy (status `uploading`) instead of making it public at once.
- **Quota fix (also for `upload!` videos):** a `quotaExceeded` answer stops the run without spending the video's attempts.
- **Database** → `xbox-status`: each Tree's mode, clips offered and waiting for YouTube. `menu!` lists `autoclips!`.
- Settings: repository variable **`XBOX_CLIPS=1`** (off until then), optional `XBOX_MAX_UPLOADS`, `XBOX_CONFIRM_HOURS`. Migration **`018_xbox_clips`**: `players.autoclips`, `media.xbox_title_id`, `xbox_flag`, `xbox_seen_at`.

### upload! as a reply to a photo or video already in the chat (5 Dec 2026)
- Reply **`upload!`** / **`subir!`** (with the usual title, @mentions, night, game, #tags) to a photo or video someone sent earlier and the bot adds *that* one: no need to send it again. The clip keeps the time it was sent to the chat (so the night and the match are right) and the person who sent it is added to its Trees; whoever says upload! confirms it, as usual.
- GroupMe's reply only carries the id of the message answered and the bot cannot read the chat history, so the webhook now keeps every chat message with a photo or video for **30 days** (migration **`017_groupme_media`**; then deleted). It works for what is sent from this deploy on; older ones still need to be sent again (the bot says so).
- Replying upload! to something already uploaded says where it is (or shows its pending summary again).

### Night pages show clips on nights without group games (4 Dec 2026)
- `/night/<date>` (and `/api/night/<date>`) no longer says "No group games that night" when that night has clips or captures: it shows them (a Halo 5 or MCC night, or a capture sent another day), with the previous / next night links. `media_only: true` in the JSON.
- A new or edited clip shows on its night page right away (`clips.clear_cache()` also forgets the cached night pages; before, it could take a few minutes).

### Gallery manager: /manage (5 Dec 2026)
- **[`/manage`](portal.py)** (EN/ES, made for the phone): every gallery item in one place: YouTube channel videos, `upload!` photos and videos (also the unconfirmed and expired ones) and what is uploaded here. Search and filters by game, tag, Tree, status, type and month, plus quick filters **Mine / No game / No #tags / No Trees / No night**.
- **Login with the GroupMe bot, no passwords:** the page shows a 6-digit code (5 minutes); you write **`login! 482913`** (or **`entrar! 482913`**) in the chat; the page logs you in for 30 days. The code works once and only in the browser that asked for it (signed session cookie). You need `iam!` first.
- **Edit an item:** title, night (same flexible dates as `upload!`, or pick a played night), game, Trees, #tags, description, notes (private, or public with a switch), publish / hide; preview next to it. A night or game set by a person is locked: the channel relink never changes it. Publishing an `upload!` photo that was never confirmed copies it to R2 first (rescues expired uploads).
- **Permissions:** every Tree edits what they uploaded and can **add Trees and #tags to anything** (that is how the channel videos get tagged); admins (`MEDIA_ADMINS`) edit, hide, publish and delete anything (deleting removes the R2 pictures; channel videos can only be hidden) and **rename / merge tags**.
- **Select several:** set the game, add or remove a tag, add a Tree, move to a night, hide or publish (items you may not change are skipped and counted).
- **History:** every change is stored with the item before and after (`media_log`); **Undo** puts it back (your own changes; admins any).
- **＋ Add captures:** pick several pictures; the phone reads the date (EXIF, Xbox file name or file date), shrinks them to 2560 px (drops EXIF/GPS) and the server stores the same WebP 1920 px + 480 px thumbnail as `upload!`. The assistant proposes the night, the Infinite match you were playing then and its Trees (or who played that night) and the game; you confirm, add #tags, publish. Published right away (publishing is the confirmation). `PORTAL_DAILY_LIMIT` (50) per member per day. Uploads go through the server, so the R2 bucket needs no CORS rules.
- **＋ Add a YouTube link** (any channel, public or unlisted): title and thumbnail from oEmbed, same assistant; a video already in the gallery (e.g. from our channel) is opened instead of duplicated.
- `/media` links to the manager; `menu!` lists `login!`.
- Settings on Render: **`SESSION_SECRET`** (required, a long random string: without it the manager is off), optional `PORTAL_DAILY_LIMIT`. Migration **`016_portal`**: `portal_logins`, `media_log`.

### New logos: ten trees in a cyan badge (4 Dec 2026)
- **Logo:** the same badge as the YouTube channel (cyan ring, orbit and little ringed planet on deep navy) with **ten trees**: pine, oak, palm, willow, cypress, baobab, cherry, maple, saguaro and acacia (`static/logos/*.png`, 256 px). One at random on every page load in the browser tab, the top bar and the home page, as before.
- **App icon and favicon are now the pine** (`logo.png` replaces `logo.svg`; `favicon.ico`, `favicon-32.png`, `apple-touch-icon.png`, `icon-192.png`, `icon-512.png`, `icon-maskable-512.png`). Installed apps may keep the old palm until the phone refreshes the icon.
- **[`make_logos.py`](make_logos.py)** now cuts everything from the art in `logo_art/` (`grid.png` with the ten badges, `pine.png` in high resolution): finds each badge by its ring, makes the outside transparent (navy for the maskable and Apple icons) and saves 256-color PNGs. The old SVG logos are gone.

### Gallery videos to YouTube, behind a switch (4 Dec 2026)
- **[`yt_upload.py`](yt_upload.py)** copies the confirmed `upload!` / `subir!` videos from GroupMe to the **Trees In Space channel** (YouTube Data API v3, `videos.insert`, resumable upload in 8 MB chunks that resumes after a 5xx; only the `youtube.upload` scope). Title from the gallery, description with the Trees, the game, `#night YYYY-MM-DD`, the night page link and the #tags; Gaming category, not made for kids, embeddable, `YT_PRIVACY` (public). The row then becomes a YouTube video (night and game locked; the GroupMe link kept), so the channel feed finds it already stored: no duplicate, no second announcement.
- **Off by default:** workflow **Upload to YouTube** (4 runs a day + by hand, with a dry run) only runs with the repository variable `YOUTUBE_AUTO_UPLOAD=1` and the secrets `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_UPLOAD_REFRESH_TOKEN`. `YT_MAX_PER_RUN` (3) keeps it inside the daily quota (1600 units per upload of 10,000).
- **Audit guard:** if YouTube forces a video to private (API project not audited), the job stores a lock, alerts #bot-alerts and uploads nothing more until **Database** → `youtube-unlock` (that clip is tried again then). Failed uploads are retried up to `YT_MAX_ATTEMPTS` (3); the last failure alerts. **Database** → `youtube-status` shows the lock and the queue.
- **[`get_youtube_token.py`](get_youtube_token.py)** (standard library only, loopback + PKCE): run once with the OAuth client JSON to get the refresh token.
- **[`docs/youtube-audit.md`](docs/youtube-audit.md)**: what to set up by hand and suggested answers for Google's OAuth verification and the YouTube API Services audit form.
- Migration **`015_youtube_upload`**: `media.yt_attempts`, `yt_error`, `yt_uploaded_at`.

### Trees Roots: one combined story (4 Dec 2026)
- `/roots` is one timeline from Halo 5 (2015) to today instead of two chapters, color-coded by game: **Halo 5 blue, Infinite green**.
- **Top:** years together, days played (Halo 5 days + Infinite nights), group games, win %, Trees and infiltrations, plus a bar splitting all group games by game.
- **Year by year 2015 → today, collapsed:** each row shows the year, a blue/green bar and the days; tapping it opens the per-game numbers, the combined record and infiltrations, and the 12 months colored by game (half and half when a month had both, like Nov 2021). Halo 5 months open their first day; Infinite months open the calendar. The later Halo 5 days (2022–2026) count in their year.
- **When each Tree joined:** all Trees on one line by Tree since, blue dots for Halo 5 (open for the games of that day) and green for Infinite (links to their first night, with "played Halo 5 with Trees in 2016" when they had); a "Halo Infinite launches" marker; the later Halo 5 days as small blue dots.
- **Milestones:** first day together (Halo 5), last Halo 5 day, first Infinite night, then the Infinite ones.
- **Days per Tree** now covers both games: Halo 5 days in blue, Infinite nights in green (both in 2021). Chapter JSON gains `days_by_tree`.

### Trees Roots: Halo 5 era ends at Infinite, game colors (4 Dec 2026)
- The Halo 5 chapter now stops at Halo Infinite's launch (15 Nov 2021): 7 years, 2015–2021. The few group days in Halo 5 after that (2022, 2023, 2024, Mar 2026 in production) no longer stretch it to 2026 with near-empty years; they are listed apart under "Back to Halo 5" in "Into Infinite", each linking to its day page (`returns` in the chapter JSON).
- Each game keeps its color on `/roots`: **Halo 5 in blue** (the `/halo5` cyan: month strip, arrival dots, a "Halo 5: Guardians" tag on chapter 1) and **Halo Infinite in green** (chapter 2, "Halo Infinite" tag).

### Trees Roots: the Halo 5 era (4 Dec 2026)
- **`/roots` starts in Halo 5.** Chapter 1, "Halo 5 era", comes before Infinite (now chapter 2, with the all-time tiles moved under it): first day, years played, days with group games, group games, win % and infiltrations; year by year 2015–2022 with the 12-month strip shaded by days played (a month opens its first day).
- **Group game** = 2+ current Trees of the Halo 5 era (`tree_era = 'Halo 5'`) in the same match, by day (Halo 5 gives no time). Halo 5 gives no teams, so the result comes from the Trees; **🕵️ infiltration** = Trees won and lost the same match (some of us on the enemy team, on purpose): counted on its own, kept out of the W-L record.
- **When each Tree arrived:** only Halo 5-era Trees, at their approximate Tree since (`~Jun 2021`; "since launch" for 27 Oct – 3 Nov 2015). Each entry opens the group games of that day (map, mode, result, Trees).
- **Into Infinite:** who came from Halo 5 and who joined in Infinite, with "had played with Trees in Halo 5 (2016)" when they had.
- **`/roots/h5/<date>`** (and `/api/roots/h5/<date>`): one Halo 5 day: record, infiltrations, who played and every group game; "X became a Tree around this day".
- [`roots_h5.py`](roots_h5.py); the chapter is stored in `site_snapshots['roots_h5']` after every Tree since refresh and the `tree-since` task (the site never calls the Halo 5 API); day pages are read live and cached 10 minutes. `db.roots_h5_games()`, `db.roots_trees()`.

### Tree since, stored and shown (4 Dec 2026)
- **Rule B** of the report (30-day window, 3 group days, 2 different Trees) is now the group's "Tree since", chosen after the 4 Dec report: ElPrimoJorge joins in Infinite (Apr 2023) and Hidan MX late in Halo 5 (Jun 2021), as expected; 20 Halo 5 Trees and 6 Infinite ones. Fix: nobody joins before their own first group game (founders who arrived a few days after launch, like Kaboose416, get their first game instead of 27 Oct).
- Migration **`014_tree_since`**: `players.tree_since`, `tree_era` (Halo 5 / Infinite), `tree_since_source` (calculated / manual), `tree_since_calc`, `first_h5_with_tree`, `first_inf_with_tree`, `tree_since_at`.
- Recomputed with no one touching it at the end of `halo5-history`, `member-history` and every full-history block (`tree_since.refresh()`, never stops the job, alerts #bot-alerts if it fails); Database workflow task **`tree-since`** recomputes by hand and prints the table.
- Optional **"Tree since (override)"** column in the Members sheet (read by header, empty by default): a date there (`2018-11-24`, `2018-11`, `Nov 2018`, `24/11/2018`) wins over the rule. If Sheets fails nothing is saved, so a manual date is never lost.
- **Player page:** "🌳 Tree since ~Jun 2021 · Halo 5 era · played with Trees in Halo 5 since 2018" ("Halo 5's launch" for the launch week; no "~" for a manual date).
- **/halo5:** Halo 5 Trees show "Tree since ~Jun 2021" (or "launch"); those who joined in Infinite show "Played with Trees since 2016 · Tree since Infinite (2023)".

### Gallery uploads from GroupMe: upload! / subir! (4 Dec 2026)
- **`upload!`** (English) / **`subir!`** (Spanish) in the same message as a photo or video adds it to the gallery. Optional: a title, @mentions, `night <date>` / `noche <fecha>`, `game <infinite|mcc|halo 5>` / `juego …`, `#tags`. With nothing else the bot fills it in: who sent it, the night from the message time, the Infinite match the sender was playing then (and its Trees), Halo Infinite as the game and a title like "Breaker · Capture the Flag · Fri Nov 27".
- **Nothing is published without confirm!** The bot answers with a summary and a code (`[K7]`); `confirm!` / `confirmar!` publishes, `cancel!` / `cancelar!` drops it. Replying to the summary with `night …`, `game …`, `title …`, @mentions or #tags fixes it; a reply with `ok` / `sí` confirms. Only the author or a `MEDIA_ADMINS` admin (default: Hidan MX, Man Of War, Vinndicationn, Hmmvvee98) decides. Unconfirmed uploads expire after `UPLOAD_CONFIRM_HOURS` (24) and are never published; the next ggs / 6 am recap mentions what is still waiting, once.
- **Bilingual:** the command word decides the language of every answer about that upload and how plain numbers in dates read (`upload!` month/day, `subir!` day/month). Texts in [`i18n.py`](i18n.py).
- **Flexible dates** ([`dates.py`](dates.py)): tonight / hoy, yesterday / anoche, antier, 2 days ago, monday / lunes, last friday / el viernes pasado, dec 1 / 1 de diciembre / diciembre 1, 12/01, 2026-12-01. Future dates are refused; anything unclear gets examples instead of a guess.
- **Images → Cloudflare R2** ([`r2.py`](r2.py), signed by hand with AWS Signature V4, no boto3): on confirm the photo is copied from GroupMe as a **WebP of at most 1920 px wide (quality 80) + a 480 px thumbnail, without EXIF/GPS**; the original is not kept. With a private bucket the site serves them from **`/m/<key>`** (cached for a year); set `R2_PUBLIC_BASE` to use a public bucket domain instead. Videos stay on GroupMe's servers until the YouTube upload (next PRs).
- Settings on Render: `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET` (bucket `treesinspace-media`), optional `R2_PUBLIC_BASE`, `MEDIA_ADMINS`, `UPLOAD_CONFIRM_HOURS`. New dependency: Pillow.
- `menu!` lists both commands.

### Tree since report (3 Dec 2026)
- Database workflow: **`tree-since-report`** (read only, [`tree_since.py`](tree_since.py)). Roughly when each member joined the group, from Halo 5 and Infinite together, by day: the group grows in time order and a member joins on the first day that starts a window with enough group days with people who were already Trees. Three presets side by side (window / group days / different Trees: A 30/3/1, B 30/3/2, C 60/5/2) plus the first game with a Tree in each game, and the evidence of the default. Era = Halo 5 before 15 Nov 2021. Nothing is saved yet: the chosen rule will be stored and shown after the review. Why: /halo5's "since" counts one shared game, so people who met a Tree once in Halo 5 but joined in Infinite look like Halo 5 Trees.

### Gallery: clips and captures of the nights (4 Dec 2026)
- **`/media`** (and `/api/media`) replaces `/clips` (301 redirect with the same filters; `/api/clips` still answers). Filters by **game**, Tree, **tag**, **type** (clips / captures) and month, kept in the URL (`?game=halo-5`, `?tag=clutch`, `?type=image`). Cards show the game badge, `#tags`, public notes and who uploaded it; images open in a full-size viewer and videos hosted outside YouTube play in a `<video>` tag (both ready for the next PRs).
- Migration **`013_media`**: `media` (one table for YouTube videos, images and videos: kind, source, status, night/game with locks, upload and confirmation fields), `games` (fixed list: Halo Infinite, Halo MCC, Halo 5, with aliases), `tags` / `media_tags`, `media_players` (with origin: text, mention, portal, night) and `moments` (several POVs of the same play). The 012 clips and their players are copied; `clips` / `clip_players` stay untouched and will be dropped later.
- Feed sync: `#hashtags` in the title or description become tags; "Halo 5" / "MCC" / "colección Jefe Maestro" set the game, otherwise a video linked to a night of group games is Halo Infinite. A night or game set by a person (`night_locked`, `game_locked`) is never changed by the relink.
- Recap line now points to `/media` and counts captures apart ("🎬 2 new clips · 📸 3 new captures → …/media").
- **`/privacy`** and **`/terms`** (English and Spanish), linked in the footer of every page: what data the site and bot use, YouTube API Services (links to the YouTube Terms of Service and Google Privacy Policy, how to revoke access), retention, admins as contact. Optional `CONTACT_EMAIL`.
- Plan and decisions: `treebot-plan-galeria.md` and `treebot-galeria-cero-esfuerzo.md` in the project.

### Soundboard (3 Dec 2026)
- **`/soundboard`** (and `/api/soundboard`): every Halo announcer clip of the group on one page. A big "Welcome to Trees in Space" pad, then two tabs: **😂 Sounds** (25 funny clips: Back Out, Hold the Flag, Perfect Game, Rage Quit…) and **🌴 Trees** (one pad per Tree, gamerpic or initials, A–Z; `#trees` opens it). **🔀 Random** plays a clip of the open tab; **📣 Roll call** (Trees tab) plays everyone in order (tap again, or any pad, to stop). One clip at a time; clips download only when tapped, so the page stays light. A card on the home page (the top bar stays Members · Calendar · Roles).
- [`soundboard.py`](soundboard.py) reads the clips from `callouts.CALLOUTS`, so a new name clip shows up here and on the player page at once. `EXTRAS` holds clips with no gamertag yet (LayingPipe); `GROUP` holds the Welcome pad; `SOUNDS` lists the clips in `static/sounds/fx/` (re-encoded mono 64 kbps, ~25 KB each; a test checks every file there has a line).

### Members audit and full history for new members (3 Dec 2026)
- **Why:** a member written wrong in the sheet ("cam608" for **cam 680**) resolved to someone else's Xbox account. The bot stored a stranger's games, the real Cam showed up in `/wingmen` as an ally and had no "Tree since" in `/halo5`.
- Database workflow: **`members-audit`** (read only, [`members_audit.py`](members_audit.py)). Per member: sheet gamertags Xbox does not find, the gamertag Xbox has now for the stored XUID (renamed?), Infinite games and group games (2+ members on the same team), Halo 5 games and group games, whether each full history is complete. Members with no or very few Infinite group games (`AUDIT_FEW_GROUP_GAMES`, default 5) are marked to check, with the allies from Wingmen whose name is similar (same letters or a close spelling): the likely real account. The report is in the job summary; nothing is changed.
- Database workflow: **`member-history`** (gamertag input, [`member_history.py`](member_history.py)): one member's whole history without `HISTORY_BACKFILL` or the scheduler. Infinite: scans only that member (a fixed gamertag is a new XUID, so it starts from scratch) and fills the queue (game nights are recomputed as usual). Halo 5: service record, Spartan images and match history, then the `/halo5` snapshot is rebuilt. Then Wingmen refresh. Resumable: run it again if the summary says it is not finished.
- **Add member** now runs `member-history` after the 90-day backfill (job timeout 180 minutes; needs the `HALO5_API_KEY` secret for the Halo 5 part). The `iam!` welcome says the rest of the history comes in an hour or two.
- `db.members_audit_stats()`, `db.member_history_state()`.

### Clips (3 Dec 2026)
- **`/clips`** (and `/api/clips`): the whole Trees in Space YouTube channel as a gallery. The YouTube player (youtube-nocookie) loads only when someone taps play, so the page stays light. Filters by Tree and by month, kept in the URL (`?player=<gamertag>`, `?month=YYYY-MM`; `?v=<video id>` opens one clip). "Coming soon" while `YOUTUBE_CHANNEL_ID` is not set. A card on the home page with the count (the top bar stays Members · Calendar · Roles).
- **Player page:** a "Clips" section with their last 6 and a link to `/clips?player=<gamertag>`. **Night page:** "Clips of the night". **Calendar:** 🎬 on the nights with clips.
- **Source:** the channel's RSS feed (latest 15 videos, no API key, no quota), read by `clips.py sync` in every "Ingest matches" run and before each ggs recap. Everything is stored (migration `012_clips`: `clips`, `clip_players`), so the page keeps the whole channel. A video made private or deleted leaves the feed and is hidden (`clips.hidden`, also settable by hand). A failed read never stops the run: it alerts #bot-alerts.
- **Links:** a member's gamertag in the title or description (case and spaces ignored, `@` ok) tags the clip; `#night YYYY-MM-DD` in the description sets its night, otherwise the night it was published in. Only nights with group games count. Links are recomputed after every sync, so new members and history-filled nights pick up old clips.
- **GroupMe:** no post of its own. The ggs / 6 am recap adds "🎬 2 new clips → …/clips" (or "🎬 New clip: <title>") for clips not announced yet; they are marked announced only after the recap is posted.
- Database workflow: **`clips-sync`** (read the feed now and print the stored clips).

### Shenanigans (2 Dec 2026)
- **`/shenanigans`** (and `/api/shenanigans`): one page, three tabs (`#perfect`, `#holdtheflag`, `#69`), each with its records, year / Tree filters (`?player=<gamertag>` preselects a Tree) and the games (night, map, mode, score, Trees). A card on the home page with the three counts.
  - **Perfect Games:** matchmade group wins where every human of the other team left before the end (bots are never stored, so they never count). Shows when the last one left.
  - **Hold the Flag:** matchmade CTF (One Flag included) and Stockpile games longer than `HTF_MIN_MINUTES_CTF` / `HTF_MIN_MINUTES_STOCKPILE` (default 25 minutes; the probe showed the group's normal CTF games end before ~22). Shows who held the flag or the seeds longest.
  - **69 Club:** Slayer, Fiesta and SWAT games (Team Snipers and other Slayer variants are Slayer) where the other team finished on exactly 69, **win or lose**. It moves here from `/records`, which now links to the tab.
- The ggs and 6 am recaps add one line per kind when the night had any, with the link.
- Migration `011_shenanigans`: `matches.variant_name` (so One Flag is told apart from CTF; the ingestion and the full history now read the variant name) and `match_rivals.present_at_completion` / `left_in_progress`.
- Database workflow: **`shenanigans-backfill`** reads the stored group wins (and the Hold the Flag games without a variant name) again from Halo to fill those columns, 1,500 per run (the `days` input sets another limit); run it again until it says there is nothing left. **`shenanigans-probe`**: read-only report (game lengths, perfect-game candidates, 69s).

### Faster full history (2 Dec 2026)
- **Batched fill:** `history.py fill` fetches `HISTORY_FILL_BATCH` matches (default 25) at a time, up to 4 in flight behind one gate of 4 Halo requests/s (SPNKr's own limiter waits after each request, so it does not cap concurrent calls), then saves the whole batch (matches, teams, member rows and, inside `HISTORY_RIVALS_DAYS`, rivals) and marks it done in `history_queue` in **one transaction** (`db.save_matches`, `executemany`, rows in key order). If the batch cannot be saved it is retried match by match, so only the bad match counts a try (`HISTORY_MAX_TRIES` still leaves it as failed). Matches the normal ingestion already stored are still marked done without calling Halo.
- **Parallel scan:** `scan` pages `HISTORY_SCAN_WORKERS` members at a time (default 3) through the same 4 requests/s gate. A member is only paged by one worker and each page is saved with its cursor in one transaction, so a block can stop anywhere.
- **Five 45-minute blocks a day:** `HISTORY_RUN_UTC` takes any number of `HH:MM` (default `10:23,13:23,16:23,19:23,21:23` UTC = 04:23, 07:23, 10:23, 13:23, 15:23 Mexico City). Jobs are `history-HHMM` and runs are named "Full history (HH:MM)". The cron backup matches; a test checks the default times against daily (06:17), night (08:47), morning (12:00) and quiet hours. `HISTORY_BLOCK_MINUTES` defaults to 45 (and now applies to the bot's runs too), the workflow timeout is 90 minutes, and a scheduled block that would reach 18:00 Mexico City is cut short.
- **Game nights:** `nights.recompute_range` works in chunks of 90 nights: one query reads their matches and one transaction saves them (`db.save_nights`), instead of several round trips per night (a 10-minute fill spent ~7 minutes recomputing nights). Each chunk holds a Postgres advisory lock per night (`db.nights_lock`), so a block, "Ingest matches" and ggs never rebuild the same night at once (a slower writer could otherwise save stale numbers).
- **Job summary:** seconds per match (Halo vs. saving), matches and pages per minute, batches saved one by one, and an ETA at the block's pace (blocks and days left; a scan-only run gives the scan's ETA).

### Halo 5 archive (2 Dec 2026)
- **`/halo5`** (and `/api/halo5`): where Trees in Space began. "Where it all began" (first Trees game on record, years, games and hours of the Trees, games with 2+ Trees), a hall of fame (most hours, best K/D and win rate with 100+ Arena games, king of Warzone, highest Spartan Rank, the most common top weapon), a card per Tree (Spartan render and emblem, SR, games, win %, K/D, hours, favorite weapon and medal, **"Tree since"** = first game with another Tree, games together) and the group's favorite maps and modes. Its own look (UNSC navy, cyan, Guardian amber, Oxanium). A card on the home page (the top bar stays light: Members, Calendar, Roles).
- Halo 5 is frozen: filled once by hand and read from `site_snapshots['halo5']`; **the site never calls the Halo 5 API**. Database workflow: **`halo5-sync`** (service records + images, ~3 min) and **`halo5-history`** (every Tree's match history, resumable in 100-minute runs; only match id, day, map, mode and result are kept). Migration `010_halo5` (`h5_players` with the PNGs, `h5_matches`, `h5_match_players`, `h5_scan`). Images served from `/halo5/img/<xuid>/spartan.png|emblem.png` with a week of cache.
- Names come from `halo5_names.json` (58 weapons, 184 medals, 47 maps, 18 map variants, 13 modes): the official Metadata API answers 401 on Halo's side, even from the developer portal. Maps use the played map variant (Truth, Fathom…) and fall back to the base map; unnamed Forge maps are left out.
- The probe now uses the portal host `s3publicapis.azure-api.net` (`HALO5_API_BASE` overrides it) and shows the API's own error text with the key redacted.

### Get the app opens the guide first (2 Dec 2026)
- The **Get the app** tile always opens the install guide (it used to jump straight to the browser's install prompt on Chrome / Android). Where the browser can install the site, the guide shows a green **Add to home screen** button at the top that opens that prompt; the illustrated steps stay below as the fallback.

### Lighter top bar and a phone-first members page (2 Dec 2026)
- **Top bar:** only Members, Calendar and Roles. Most Wanted, Wingmen, Records and Trees Roots are on the home page cards.
- **`/members` redesigned for phones:** a short title with the count, a sticky toolbar (search, role chips with counts that scroll sideways, A–Z / Active sort), and one compact row per Tree (gamerpic, gamertag, roles, nights in the last 30 days or the last night played, name clip). About twice as many Trees per screen. Two columns on tablets, three on computers.
- `/api/members` adds `recent_nights` and `last_night` per Tree (new `db.members_activity()`); without a database they are empty and the sort is hidden.

### Logo, installable site and the bottom banner (2 Dec 2026)
- **Logo:** a tree on a little green world with a ringed planet. Six trees (palm, pine, oak, cherry, baobab, maple; `static/logos/`, built by `make_logos.py`), one at random on every page load in the browser tab (favicon), the top bar and the home page (the same tree in all three). `favicon.ico` (fallback for browsers without SVG favicons) and the app icon stay the palm (`static/logo.svg`, `favicon.ico`, `apple-touch-icon.png`, `icon-192.png`, `icon-512.png`, `icon-maskable-512.png`): phones keep one fixed icon.
- **The site installs like an app:** `/manifest.webmanifest` (standalone, night-sky theme, shortcuts to Calendar / Most Wanted / Records) and the Apple tags on every page (`_head.html`).
- **Bottom banner on every page** (`_sitefoot.html`): three compact tiles on one row, also on phones. **Get the app** (one tap opens the browser's own install prompt where it offers one; elsewhere a guide with illustrated steps for iPhone / iPad, Android and computers, opening on the visitor's device; inside the installed app it becomes "Share the app"), **Suggestions** and **Snake Magic**. The Snake Magic promo and the Suggestion Box left the top of the records page.

### Name callouts (2 Dec 2026)
- The Halo medal announcer says each Tree's name: a small 🔊 on every card in `/members`, next to the name on `/player/<gamertag>` and next to the MVP on `/night/<date>`. Trees without a clip show no button.
- 24 clips in `static/sounds/names/` (mono 64 kbps, ~20 KB each, ~450 KB total); a clip downloads only when clicked, so pages weigh the same. Mapping in `callouts.py`; `laying-pipe.mp3` is waiting for its Tree's gamertag.
- Fix: Add member's backfill now matches the gamertag without spaces, like the sheet (it failed for "cam 608" → Xbox "cam608").

### Halo 5 API probe (2 Dec 2026)
- **`halo5_probe.py`** (Database workflow → task `halo5-probe`): read-only look at the official Halo 5 API before building a Halo 5 portal. Arena and Warzone service records for every active member (batches of 32), how far back Hidan MX's match history goes (counted in memory, never stored; favourite maps and modes from the same pages), and whether the Spartan render and emblem endpoints answer. Reports the API calls it cost.
- Client keeps under 10 requests / 10 s and retries 429 and 5xx with backoff (`Retry-After` when sent). The key (`HALO5_API_KEY` secret; `HALO5_API_KEY_primary` / `_secondary` also accepted) only goes in the header: never logged or written to the report. Never touches the database beyond reading `players`; migrations do not run for this task.
- Summary on the run page and a `halo5-probe` artifact with the JSON report.

### Trees Roots (2 Dec 2026)
- **`/roots`** (and `/api/roots`): the story of the group in Halo Infinite. All-time nights, group games and win %; every year with its record and a 12-month strip (each month opens in the calendar); **when each Tree joined** (first group night; those there in the launch week, 15–22 Nov 2021, show as "since launch"); milestones (first night stored, biggest night, longest run of nights in a row, nights #100 / #250 / #500 / #1000…); and nights per Tree per year.
- Grows on its own as the full-history backfill fills older nights; while it runs, the page says how far back the history goes and how many games are left. Only current Trees count. Web only: nothing is posted to GroupMe.
- From `game_nights` / `night_attendance` only (`roots.py`, new `db.roots_nights()`), cached 10 minutes. "Roots" in the top bar and a card on the home page.

### New home page (2 Dec 2026)
- **`/` is now a home page** instead of the records: the last night played (or tonight, live) with its record, awards and who came; this month's calendar; the top 3 Most Wanted bounties; the Trees with their gamerpics (most nights in the last 30 days first); all-time nights, group games and win %; and a card for every section. JSON at `/api/home`.
- **Records moved to `/records`** (same page; "Records" in the top bar points there). `/api/records` does not change.
- Reads only the database and the stored Most Wanted snapshot (no Google Sheets, no Halo), cached 2 minutes. Each part loads on its own: if one fails the rest still shows, and without a database the page still renders its links (it used to answer 503 when the sheet failed).

### Faster Most Wanted page (1 Dec 2026)
- **/most-wanted, /blacklist and `wanted!` read a stored snapshot** (new table `site_snapshots`, migration 009) instead of rebuilding a year of encounters on every visit. The snapshot is written by the Most Wanted refresh after the night ingestion and the backfills, so the data changes exactly when it did before. Without a snapshot (first deploy) the board is built live, as before.
### iam!: new people become Trees (1 Dec 2026)
- **`iam! <gamertag>`** links whoever writes it in GroupMe to their gamertag in the Members sheet (GroupMe ID and name), so `mystats!` works for them. If the gamertag isn't a member yet, the bot starts **Add member** (Xbox check, Members + Roles, 90 days of games): being in the chat is what makes you a Tree. Add member then says in GroupMe how it went.
- **Never overwrites:** a gamertag already linked to another GroupMe ID, or a GroupMe ID already linked to another gamertag, is left alone and reported in #bot-alerts. A typo close to an unlinked member gets "Did you mean ...?".
- **Asks only when it makes sense:** a welcome when GroupMe says someone joined or was added, and `mystats!` from someone unknown answers with how to use `iam!`. No messages on normal chat.
- Add member workflow: new optional inputs `groupme_id` and `groupme_name` (the bot fills them).

### Cleaner Google Sheet and the 69 Club (1 Dec 2026)
- **Members sheet read by its headers.** "Trees in Space Members" can now be a plain table with `Gamertag`, `GroupMe name`, `GroupMe ID` and `Halo Tracker` columns (any order). Without that header row the old layout (AB/AC/AD, profile in J) still works, so the sheet can be switched after this deploy. Used by `mystats!`, name changes, Add member, the daily job, ingestion and the members list.
- **`daysoff!` removed** (and the "Unofficial Medals" sheet is no longer read).
- **The 69 Club** on the records page: group wins where the other team finished on exactly 69, from the saved night recaps, with the squad and links to the night page and the match. Hidden when there are none or the database is off.

### Phase 0 — Assessment (26 Nov 2026)
- Data-flow map, weak points ranked by risk and dependency review. No code changes.

### Phase 1 — Stability
- **Python 3.11 everywhere.** Render now reads `.python-version` (it was on 3.7, unsupported since 2023). `runtime.txt` removed (Render ignored it). Flask 3.1, gunicorn 23, one gspread version (6.1.4) for the bot and the scripts.
- **GroupMe webhook answers immediately.** Commands run in a background thread (`gunicorn --threads 4`), so a slow spreadsheet no longer holds the request. Same commands, same replies.
- **Optional webhook secret** (`WEBHOOK_TOKEN`): when set, the callback URL must include `?token=...`.
- **`/health`** returns JSON (version, Python, uptime, config). `/health?deep=1` also checks Google Sheets.
- **Alerts to Discord** (`alerts.py`, `DISCORD_ALERT_WEBHOOK`): workflow failures, Halo login failures, Sheets errors and bot crashes, at most once every 10 min per kind.
- **The Halo token no longer expires.** `halo_auth.py` keeps the refresh token that Microsoft returns on every login and saves it into the `HALO_REFRESH_TOKEN` secret (needs `GH_SECRETS_TOKEN`).
- **The daily job runs on time.** The bot starts "Update Halo records" at 00:17 Mexico City (`scheduler.py`); GitHub's cron stays as a backup and skips itself if the job already ran.
- **Retries:** GroupMe posts (3 attempts) and Google Sheets (gspread `BackOffHTTPClient`).
- **Safer "Player Stats":** writes first and clears leftovers after (it used to clear the sheet first), and keeps yesterday's row for anyone Halo failed to answer for.
- **Tests:** 37 `pytest` tests and a CI workflow on every pull request.
- **Cleanup:** removed unused files (`app copy`, `prueba.py`, `local_tests.py`, `spreadsheet.py`, `Untitled-*`, `.vscode/`).

### Phase 2 — Postgres on Neon
- **Match history in PostgreSQL (Neon).** New tables: `players`, `matches`, `match_teams`, `match_players` (one row per member per match: K/D/A, damage, accuracy, score, medals and per-mode stats in JSONB), `stats_snapshots`, `coach_cache` (for Phase 4) and `ingest_runs`. Only Trees in Space members are stored.
- **`db.py`:** psycopg 3 with a connection pool that keeps no idle connections (so Neon can suspend), `sslmode=require` forced, prepared statements off for Neon's pooler.
- **Versioned migrations** in `migrations/` and an idempotent `migrate.py` (transaction + advisory lock per file, checksum check). Workflows run it before touching the database.
- **Idempotent ingestion** (`ingest.py`): the match history tells which (match, member) rows are missing; only those matches are requested from Halo, and everything is saved with `ON CONFLICT DO NOTHING`. Runs in the daily job, at 22:47 and 01:47 Mexico City (new **Ingest matches** workflow) and on every `ggs`.
- **Easy new members:** **Add member** also backfills their history (90 days by default), and anyone new or returning in the members sheet gets 30 days automatically. Removed members keep their history (`active = false`).
- **One-time import** from the "XUIDs" and "Player Stats" sheets (`import_sheets.py`) and a manual **Database** workflow (`status`, `migrate`, `import-sheets`, `backfill`; Neon branch `dev` or `production`).
- **`ggs` reads from the database** and only asks Halo for what is missing. Same message as before. If the database fails it alerts and builds the recap straight from Halo.
- **Daily stats snapshots** in `stats_snapshots`; the "Player Stats" sheet is still written first and stays the readable view.
- **`/health?deep=1`** now also checks the database (short timeout, runs next to the Sheets check, never takes the endpoint down) and shows the last ingestion.
- **Tests:** 55 `pytest` tests; CI starts a throwaway Postgres 16 for the database tests.

### Phase 3 — Night awards and player pages
- **Night awards** ([`awards.py`](awards.py)): after game night, a GroupMe post with 👑 MVP (personal score per game, so objective players can win), 📈 most improved (KDA per game vs. their own 30-day average) and 🤝 best duo (best win % together, 5+ games). Only positive things are posted. Off until the repository variable `NIGHT_AWARDS` is `1`.
- **Never posted twice:** the night is claimed in the new `night_awards` table before posting (migration `002_night_awards`); if GroupMe fails the claim is released so the next run retries. Nothing is posted after noon (Mexico City) of the next day.
- **The night ingestion runs on time:** GitHub's 01:47 cron started 10 hours late on 27 Nov, so the bot now starts **Ingest matches** (`source=night`) at 01:47 Mexico City itself ([`scheduler.py`](scheduler.py) now handles several jobs; `NIGHT_RUN_UTC`). The awards run right after it.
- **Awards preview:** Actions → **Database** → `awards-preview` prints the awards of any night without posting.
- **Player page** `/player/<gamertag>` and `/api/player/<gamertag>` ([`player_page.py`](player_page.py), [`templates/player.html`](templates/player.html)): 30-day tiles compared with the group average, a daily trend chart (KDA, K/D, win %, damage, games; plain SVG, no chart library), strongest maps and modes and the ones to work on, best duos, every map and mode, and the last 10 matches. Linked from the members list on `/` and from every gamertag on `/roles`; cached 5 minutes.
- **mystats!** adds a link to your own page (where the "to work on" lists live; they never go to GroupMe).
- **Tests:** 80 `pytest` tests.

### Phase 3.5 — Game-night calendar
- **One definition of "a night"** ([`nights.py`](nights.py)): 16:00 to 10:00 Mexico City, used by the awards, `ggs`, the 6 am recap and the pages, so they always agree.
- **`game_nights` and `night_attendance` tables** (migration `004_game_nights`): one row per night with W‑L‑T and the recap (matches + leaders) as JSONB, plus who came. Rebuilt from the database only (never Halo) after every ingestion and in the 6 am job; **Database** → `nights-backfill` loads the history.
- **`ggs` works the next day:** it recaps tonight if tonight has group games, otherwise the most recent night that does. The title carries the date ("GGs — Fri Nov 27") and the message ends with a link to `/night/<date>`. The bot writes down when ggs was said (only between 16:00 and 06:00 counts).
- **6 am recap** ([`morning_ggs.py`](morning_ggs.py)): new `morning` job in [`scheduler.py`](scheduler.py) (`MORNING_RUN_UTC`, 06:00 Mexico City) starts **Ingest matches** with `source=morning`; if the night had group games and nobody said ggs, the recap is posted. Off until the repository variable `MORNING_GGS` is `1`. Never twice (reserved in `game_nights.auto_posted_at`, released if GroupMe fails), never after 10:00. **Database** → `morning-preview` prints it.
- **Night job at 02:47** Mexico City (`NIGHT_RUN_UTC` 08:47 UTC; the group now plays until ~2 am), cron backup too. The night and morning jobs share `ingest.yml`, so its run name now carries the source and each job only counts its own runs.
- **Pages:** `/calendar` (month view, nights shaded by number of games, month navigation; `/api/calendar?month=YYYY-MM`) and `/night/<YYYY-MM-DD>` (who came with gamerpics and links, W‑L‑T, games, leaders and that night's awards; `/api/night/<date>`). Only who came is shown. "Calendar" in the top bar; "nights played (30 days)" on the player page.
- **Follow-up:** on `/night` the awards card no longer stretches with an empty gap next to a taller leaders card, and **Database** → `morning-preview` with no date shows the last night with group games (it used to pick tonight, which has none in the afternoon).
- **Tests:** 110 `pytest` tests (night edges at 16:00 / 10:00 and across months, ggs the next day, the 6 am rule with and without ggs and against double posting, the pages).


### Phase 4 — Most Wanted (data)
- **Rivals in the database:** migration `005_rivals` adds `rivals`, `match_rivals` (every other human player of a fetched match; bots left out), `matches.rivals_saved` and `nemeses`. The ingestion saves them for every match it fetches.
- **`ingest.py --rivals`** (Database → `rivals-backfill`): one year of group games. Only matches where 2+ members appear are fetched, newest first; stored matches without rivals are fetched once more. Idempotent, `--limit` to split it.
- **`most_wanted.py`:** encounters (rival on the other team in a group game, `nights.group_games`), record, bounty (100/+250/−150 cR, never below 0), label (Dominates us / Even rival / Our customer), their stats, who faced them, maps and modes. Earned = 10+ encounters in 365 days. `--preview` (Database → `wanted-preview`).
- **Sheet "Most Wanted"** for the declared nemeses, synced by the night run and the backfills; rival gamertags and gamerpics looked up for those with 5+ encounters. Never breaks the ingestion (alerts instead).

### Phase 4 — Most Wanted (pages)
- **`/most-wanted`** (and `/api/most-wanted`): posters (declared first, then the 12 earned rivals with the highest bounty; the rest in a list). **`/blacklist`** (and `/api/blacklist`): a dossier per declared nemesis with record, last 30 days, K/D both ways, reward trend, maps, modes, who faced them and the last encounters. "Most Wanted" in the top bar.
- **`wanted!`** in GroupMe: top 5 bounties. **ggs / 6 am recap:** up to 3 "Most Wanted spotted" lines for the tracked rivals met that night.
- Earned rivals are ordered by bounty (was encounters).
### Phase 4 — Wingmen and Honorary Trees (1 Dec 2026)
- **`/wingmen`** (+ `/api/wingmen`): the allies' side of Most Wanted. Non-members who play on the group's team (game together = group game with them on that team), from the `match_rivals` data already stored: no new Halo requests for games.
- **Honorary Trees:** new sheet "Honorary Trees" (Gamertag, Apodo, Notas, Nominado por, Fecha), synced every night into the new `honoraries` table (migration 007). Each one gets a dossier: our record with them vs. the group overall, their K/D with us, the Trees' K/D with them, modes, maps, who they play with most and the last games together.
- **Frequent wingmen:** anyone with 10+ games together in the last year (`WINGMEN_MIN_GAMES`), as cards plus a compact list.
- **Graduated:** an honorary who becomes a member leaves the lists and shows as "Honorary → Tree" with a link to their player page.
- **Tabs** Most Wanted · Black List · Wingmen on the three pages. No new link in the top bar.
- `python wingmen.py --preview` and the **wingmen-preview** task in the Database workflow.

### Full match history (1 Dec 2026)
- **`history.py`** + workflow **Full history**: the members' whole Halo Infinite history (back to Nov 2021) in short scheduled blocks (10:23 and 15:23 Mexico City, 25 minutes each). Pilot first (PR #15): one member's history reached Nov 2021 and 24 sampled matches from 2021 to 2026 read fine.
- **Two steps that resume:** `scan` pages each member's history once and remembers where it stopped (`history_scan`); matches that still miss a member row go to `history_queue`. `fill` fetches them newest first, saves them like `ingest.py` and marks them done. Matches the nightly ingestion already stored are marked without asking Halo. `auto` (the scheduled block) splits the time between both until every member is scanned. New members get their full history the same way.
- **Kept small:** rivals only for matches newer than `HISTORY_RIVALS_DAYS` (default 365, the Most Wanted window). Game nights are recomputed for the dates each block touched, so the calendar fills back to 2021.
- **Safe to leave on:** the repository variable `HISTORY_BACKFILL` = `1` turns the schedule on; `--quiet-hours` skips game time (18:00–04:00 Mexico City) even if GitHub's cron is late; a match that fails `HISTORY_MAX_TRIES` (3) times is left as failed; the run that empties the queue posts one note to #bot-alerts. Each run writes its progress to the job summary (`python history.py status` too).
- **Data:** migration `008_history_queue` (`history_scan`, `history_queue`).
- **The bot starts the blocks** (`scheduler.py`, jobs `history-a` / `history-b`, `HISTORY_RUN_UTC`, default `16:23,21:23`; `off` turns them off): on the first day GitHub's cron never arrived. Runs are named "Full history (a|b|manual)" so each block only counts its own; bot runs only work while `HISTORY_BACKFILL` is 1 and respect game time.

### Small fixes
- **One Flag records show the score too:** `3-0 / 11:48` (still ranked by time; old `11:48` rows compare fine).
- **snakemagic!** links to `https://snakemagic.com` now that HTTPS is enforced.
- **Members page** (`/members`, `/api/members`): a card per member with their Xbox gamerpic (initials when there is none) and role tags, with search. "Members" is now in the top bar on every page; the old Members tab on the records page was removed (the "trees in the group" tile links to the new page). The player page shows the gamerpic too. Ingestion saves the gamerpics (migration `003_gamerpics`, one Halo profile request per 50 members; a failure never stops the ingestion).

### Less noise in GroupMe (1 Dec 2026)
- **One post per night.** The 02:47 run no longer posts the Night awards: it computes and saves them (`night_awards`, still read by the night page and the monthly recap), and they go out inside the `ggs` answer or the 6 am recap, between the leaders and the link (`awards.recap_lines()`, `nights.recap_extras()`). `python awards.py --post` keeps the old separate post for a manual run.
- **Minimum games for the 6 am recap:** `MORNING_MIN_GAMES` (default 3). A night with one or two quick games gets no automatic post; `ggs` still always answers.
- **Most Wanted in one line:** `🎯 Most Wanted spotted: A ⭐ (1-0), B (2-1), C (1-0) +3 more: …/most-wanted` instead of a line per rival.
- **Tests:** 156 `pytest` tests.

## 1.0.0 (frozen 18 Nov 2026)
- Release: https://github.com/AlexVerboo/treebot/releases/tag/v1.0.0

### Search, calendar filters, year view, streaks and monthly recap
- **Search box in the top bar** (every page) backed by `/api/search`: members, rivals (5+ encounters or declared, also by nickname), maps, modes and dates (`nov 27`, `2026-11-27`, `november 2026`). Tolerates typos with `pg_trgm`, ignores case and spaces. Keyboard: arrows, Enter, Esc, `/`.
- **Calendar filters** in the URL: `player` (one or two together), `rival` (encounters only), `map`, `mode`, `result`, `min_games`. Non-matching nights are drawn dashed; totals only count the matching ones. Same parameters on `/api/calendar`.
- **Year view** `/calendar?year=YYYY`: 12 months as a heat map with the same filters and totals; Month / Year switch.
- **Streaks and attendance** (`attendance.py`): current and longest streak plus nights per month on the player page; who came this month and the 🌲 Iron Tree on the month view. Nights nobody played never break a streak.
- **Monthly recap** (`monthly_recap.py`): posted by the morning run on the 1st (retried until `MONTHLY_RECAP_MAX_DAY`, default 3) when `MONTHLY_RECAP` = `1`; never twice (`monthly_recaps`, released if GroupMe fails). **Database** → `recap-preview` / `recap-post`. Shown on the month view once the month is over.
- **Migration `006_search_streaks_recaps`:** `pg_trgm`, two partial trigram indexes on rival gamertags, `night_games` (filled from the stored recaps) and `monthly_recaps`. `/blacklist` dossiers now have anchors and a link to the calendar filtered by that rival.
- **Tests:** 150 `pytest` tests.
