# Trees in Space — TreeBot

**English** · [Español](#español)

TreeBot is the bot and web portal for **Trees in Space**, a Halo Infinite player community on Xbox. It automates what used to be tracked by hand in a spreadsheet: it detects group records from real match data, computes per-player and per-role stats, and publishes them on a public website and in the group's GroupMe chat.

**Live demo:** [records](https://treebot-vunp.onrender.com) · [roles](https://treebot-vunp.onrender.com/roles)

## Tech stack

| Layer | Technology |
|---|---|
| Language | Python 3.11 (web bot on Render and automation scripts) |
| Web / bot | Flask, Gunicorn, Jinja2 templates |
| Data | Google Sheets (`gspread` + a Google Cloud service account) for members, roles and readable records; PostgreSQL on Neon (`psycopg` 3 + connection pool) for match history (v2.0) |
| External APIs | Halo Infinite (unofficial API via [SPNKr](https://pypi.org/project/spnkr/)), Xbox Live (auth through a Microsoft Entra ID app), GroupMe Bots API, GitHub REST API (`workflow_dispatch`) |
| Automation | GitHub Actions (cron, manual runs, API-triggered runs) |
| Hosting | Render (web service, `Procfile` + Gunicorn) |
| Secrets | GitHub Secrets and Render environment variables |

## Architecture

- **Web bot ([`app.py`](app.py), Flask on Render):** receives GroupMe messages through a webhook, answers commands (records, personal stats, menu), and serves the public records and roles pages plus JSON endpoints.
- **Data layer ([`sheets.py`](sheets.py)):** a single Google Sheets access module with a 5‑minute in-memory cache, shared by the bot and the scripts.
- **GitHub Actions workers:** scripts that query the Halo API and write to the sheet or to GroupMe: [`records_updater.py`](records_updater.py), [`player_stats_updater.py`](player_stats_updater.py), [`ggs_summary.py`](ggs_summary.py), [`add_member.py`](add_member.py).
- **Google Sheets:** source of truth for members and roles, and the readable view of records and stats, plus a cache of Xbox IDs (XUIDs).
- **PostgreSQL on Neon (v2.0, [`db.py`](db.py)):** match history of every member (one row per member per match, medals in JSONB) and a daily snapshot of each service record. Schema in [`migrations/`](migrations), applied by [`migrate.py`](migrate.py); filled by [`ingest.py`](ingest.py).

```mermaid
flowchart LR
    U[Members] -->|messages| GM[GroupMe]
    GM -->|webhook| BOT[Flask bot<br/>Render]
    BOT -->|replies| GM
    BOT <-->|read| GS[(Google Sheets)]
    BOT -->|dispatch| GHA[GitHub Actions]
    GHA -->|SPNKr| HALO[Halo Infinite API]
    GHA -->|auth| XBL[Xbox Live / Entra ID]
    GHA -->|write| GS
    GHA <-->|matches| PG[(Postgres<br/>Neon)]
    GHA -->|recaps| GM
    BOT --> WEB[Public site<br/>records & roles]
    WEB --> U
```

## Data flow

1. **Source: Halo Infinite matches** *(automated)*. A daily workflow authenticates with Xbox Live and uses SPNKr to pull each member's recent matchmaking games.
2. **Processing** *(automated)*. It keeps wins in Big Team Battle, Squad Battle and Heavies with at least 5 group members on the same team (a community rule). Each result is compared with the current record for that map and mode (fastest time, or largest Slayer margin). Lifetime service-record stats are computed per player in the same run.
3. **Storage** *(automated)*. New records are written to Google Sheets and the previous one moves to "Good Times". Stats go to their own sheet, and XUIDs are cached so lookups aren't repeated.
4. **Manual input**. Members are added through a manual workflow (gamertag as input), and each player's roles (Roamer, Anchor, Objective, Driver) are set with checkboxes in the sheet.
5. **Publishing** *(automated, on request)*. The bot reads the sheet (cached) and shows it on the public site (records, roles page with sortable tables), through JSON endpoints (`/api/records`, `/api/roles`), and as replies to GroupMe commands.
6. **Nightly recap** *(on demand, and at 6 am)*. When someone types `ggs` in the chat, the bot triggers a workflow that posts the recap of tonight (or, the next day, of the last night the group played): W‑L score, match list, per-game leaders and a link to that night's page. If nobody said ggs, the bot posts it itself at 6 am Mexico City.
7. **Night awards and player pages** *(automated, v2.0)*. At 02:47 Mexico City the bot starts the night ingestion, which then computes and saves the Night awards (MVP, most improved, best duo) from the database. They are not a post of their own: they go out inside the `ggs` answer or the 6 am recap, so the group gets one message per night. Each member has a page at `/player/<gamertag>` with their 30-day trend, best duos and strong and weak maps.
8. **Game-night calendar** *(automated, v2.0)*. `/calendar` marks every night the group played (greener = more games); `/night/<date>` shows who came, the games, the leaders and that night's awards.

## CI/CD with GitHub Actions

| Workflow | Trigger | What it does | Output |
|---|---|---|---|
| [**Update Halo records**](.github/workflows/update-records.yml) | `schedule` (daily cron, 00:17 Mexico City time) and `workflow_dispatch` with a *dry run* option | Step 1: finds new group records. Step 2 (runs even if step 1 fails): computes per-player stats and sorts the roles sheet by last match played | Updated records, player stats and roles sheets; optional GroupMe announcement |
| [**GGs summary**](.github/workflows/ggs.yml) | `workflow_dispatch`: triggered by the bot via the GitHub API, or run manually (look-back hours, *dry run*) | Stores the missing matches, recomputes the nights and posts tonight's recap (or the last night played), with the date and a link to `/night/<date>` | GroupMe message. Uses `concurrency` to avoid overlapping runs; the bot enforces a 5‑min cooldown |
| [**Add member**](.github/workflows/add-member.yml) | `workflow_dispatch` (gamertag input) | Validates the gamertag against Xbox, adds the member and saves their match history (90 days at once, then their full Infinite and Halo 5 history) | New row in the members sheet; their matches in the database |
| [**Ingest matches**](.github/workflows/ingest.yml) | Started by the bot at 02:47 (`source=night`) and 06:00 Mexico City (`source=morning`); `schedule` 22:47, 02:47 and 06:00 as backup; manual | Saves the members' new matches into Postgres (the daily job and every `ggs` do it too) and recomputes the game nights. A `night` run then saves the Night awards if `NIGHT_AWARDS=1` (no post); a `morning` run posts the recap, awards included, if nobody said ggs, the night had 3+ group games and `MORNING_GGS=1` | New rows in `matches` / `match_players` / `game_nights`; GroupMe posts |
| [**Database**](.github/workflows/database.yml) | Manual (task + Neon branch `dev` or `production`) | `status`, `migrate`, one-time `import-sheets`, `backfill`, `nights-backfill`, `awards-preview`, `morning-preview` | Schema and data in Neon; awards and recaps printed in the log |
| [**Tests**](.github/workflows/tests.yml) | Every pull request and every push to `master` | Runs the `pytest` suite | Pass/fail check on the PR |

All workflows run on `ubuntu-latest` with Python 3.11, pinned dependencies ([`requirements-updater.txt`](requirements-updater.txt)) and credentials from GitHub Secrets. The web bot is hosted separately on Render.

```mermaid
flowchart TD
    CRON[Daily cron] --> UR[Update Halo records]
    MAN1[Manual] --> UR
    UR --> S1[records_updater.py]
    S1 --> S2[player_stats_updater.py]
    S1 --> SH[(Google Sheets)]
    S2 --> SH
    S1 -.optional.-> GM[GroupMe]

    CHAT[ggs in GroupMe] --> BOT[Render bot]
    BOT -->|API dispatch| GG[GGs summary]
    MAN2[Manual] --> GG
    GG --> GM

    MAN3[Manual + gamertag] --> AM[Add member]
    AM --> SH
```

## Operations (v2.0)

Version 2.0 is in progress; see [CHANGELOG.md](CHANGELOG.md). What keeps the system running:

- **Health:** `GET /health` returns JSON (version, Python, uptime, which features are configured). `GET /health?deep=1` also checks Google Sheets. An external uptime monitor pings `/health` every 5 minutes, which also keeps the free Render instance awake.
- **Daily jobs on time:** the bot starts **Update Halo records** at 00:17 and **Ingest matches** at 02:47 (night, with the awards) and 06:00 Mexico City (morning, with the 6 am recap) through the GitHub API ([`scheduler.py`](scheduler.py)). GitHub's cron is only a backup (it often arrives 8–12 hours late).
- **Alerts:** failures go to the private Discord channel `#bot-alerts` ([`alerts.py`](alerts.py)): failed workflows, Halo login errors, Sheets errors and bot crashes.
- **Halo token renewal:** [`halo_auth.py`](halo_auth.py) saves the refresh token Microsoft returns on every login back into the `HALO_REFRESH_TOKEN` secret, so it does not expire after ~90 days. If the login ever fails, run `python get_halo_token.py` and update the secret.
- **Webhook secret:** if `WEBHOOK_TOKEN` is set on Render, the GroupMe callback URL must end in `?token=<value>`.
- **Configuration:** every environment variable is listed in [`.env.example`](.env.example).
- **Tests:** `pip install -r requirements.txt -r requirements-updater.txt pytest` and `python -m pytest`. Database tests need a throwaway local Postgres in `TEST_DATABASE_URL` (CI starts one); without it they are skipped. Never point it at Neon: the tests wipe the schema.

### Database (v2.0)

- **Connection:** `DATABASE_URL` (Neon's *pooled* string, host with `-pooler`). In GitHub Actions the secret is `NEON_PROD_POOLER` and the workflows map it (`env: DATABASE_URL: ${{ secrets.NEON_PROD_POOLER }}`); on Render the variable is `DATABASE_URL`. Without it everything works as in v1. `sslmode=require` is forced and prepared statements are off (PgBouncer).
- **Migrations:** numbered `.sql` files in [`migrations/`](migrations). `python migrate.py` applies the missing ones (each in a transaction, recorded in `schema_migrations`, safe to run again); `--status` lists them. Workflows run it before using the database. Never edit an applied file: add `002_...sql`.
- **Ingestion** ([`ingest.py`](ingest.py)): reads each member's match history, asks the database which (match, member) rows exist, and only requests the missing matches from Halo. Runs in the daily job, at 22:47, 02:47 and 06:00 Mexico City, and on every `ggs`. Each run then recomputes the game nights it touched.
- **Adding members:** run **Add member** as always; it also backfills their history. Anyone who appears in the members sheet for the first time (or comes back) also gets `INGEST_NEW_MEMBER_DAYS` (30) of history on the next ingestion. People removed from the sheet are marked `active = false` and keep their history.
- **First setup in production:** Actions → **Database** → `migrate` (production), then `import-sheets` (copies "XUIDs" and "Player Stats"), then `backfill` with the number of days to load.
- **Opening hours:** 6 pm - 3 am Mexico City (`SITE_HOURS`, `off` = always open). Visitors read saved copies of the pages (`still.py`), renewed when a job or an upload writes something; outside opening hours they also carry a "Wake the site" button. CDN steps: `docs/cdn.md`. Neon can sleep; the bot and the jobs are not affected.
- **If the database is down:** records, stats and roles keep working from Sheets; `ggs` falls back to asking Halo directly; snapshots are skipped; an alert goes to `#bot-alerts`. `GET /health?deep=1` shows `database` and the last ingestion.

### Night awards and player pages (v2.0)

- **Turn the awards on:** GitHub → Settings → Secrets and variables → Actions → Variables → `NIGHT_AWARDS` = `1`. Preview any night first with Actions → **Database** → `awards-preview` (production); it only prints.
- **When:** the bot starts **Ingest matches** with `source=night` at `NIGHT_RUN_UTC` (08:47 UTC = 02:47 Mexico City; the group plays until ~2 am). A night is 16:00 to 10:00 Mexico City ([`nights.py`](nights.py), the one definition for awards, ggs and the calendar); a run before 16:00 means last night. The night run only saves them (`night_awards` table, read by the night page and the monthly recap); they are posted inside the `ggs` answer or the 6 am recap, never on their own. `python awards.py --post` keeps the old separate post for a manual run.
- **Rules:** group games = 2+ members on the same team (like `ggs`). MVP and most improved need max(3, half the group games) games that night; most improved needs 10+ games in the previous 30 days; best duo needs 5+ games together and at least 50 % wins. Tunable with the `AWARDS_*` variables in [`.env.example`](.env.example).
- **Members page:** `/members` (and `/api/members`): every member with their Xbox gamerpic and role tags; always linked from the top bar. Gamerpics are saved in `players.gamerpic` by every ingestion (migration `003_gamerpics`); without a picture the card shows initials.
- **Home page:** `/` (and `/api/home`): last night played, this month's calendar, the Most Wanted top 3 and the Trees; reads only the database. The records live on `/records`.
- **Trees Roots:** `/roots` (and `/api/roots`): the group's story in Halo Infinite (years, when each Tree joined, milestones, nights per Tree per year). Grows as the full-history backfill runs.
- **Gallery:** `/media` (and `/api/media`; `/clips` and `/api/clips` still work) — clips and, soon, captures of the Halo nights, with filters by game (Halo Infinite, MCC, Halo 5 only), Tree, tag, type and month. Today every item is a video of the Trees in Space YouTube channel, read from its RSS feed (no API key). Set `YOUTUBE_CHANNEL_ID` (starts with `UC`) on Render and as a GitHub repository variable; without it the page says "Coming soon". Every **Ingest matches** run and every ggs sync the feed ([`clips.py`](clips.py); migration `013_media` moved the clips into the `media` table with games, tags and moments). When uploading: write the Trees' gamertags in the title or description, `#tags` for tags, "Halo 5" or "MCC" to name the game (otherwise a video linked to a night of group games is Halo Infinite), and `#night YYYY-MM-DD` if it is uploaded on another day; mark it "not made for kids" and keep embedding on, or it will not play on the site. New items get one line in the next ggs / 6 am recap. Sync now: **Database** → `clips-sync`.
- **Uploads from GroupMe:** send a photo or video with `upload!` (or `subir!` in Spanish) in the same message; optional title, @mentions, `night <date>`, `game <infinite|mcc|halo 5>`, `#tags`. The bot answers with a summary and a code; `confirm!` publishes it (nothing is public before), `cancel!` drops it, a reply to the summary fixes it; after 24 h it expires. Photos are stored in Cloudflare R2 as compressed WebP ([`uploads.py`](uploads.py), [`r2.py`](r2.py); settings in `.env.example`).
- **Trees Wrapped:** `/wrapped` and `/wrapped/<gamertag>` (and `/api/wrapped…`): the year in Halo as tap-through stories, one for the group and one per Tree with `WRAPPED_MIN_NIGHTS` (3) nights; group games only. Hidden until `WRAPPED_REVEAL` (default 2026-12-18 20:00 Mexico City; admins see a preview before), data up to the night before the reveal and, from the morning after it, up to Dec 31. `wrapped!` in GroupMe links each Tree to theirs ([`wrapped.py`](wrapped.py)).
- **Status page:** `/status` (and `/api/status`), admins only (log in at `/manage`). Shows the last run of each workflow and whether the scheduled ones are stale, when `GH_DISPATCH_TOKEN` expires, the last ingestion (Halo login), the YouTube queue and lock, gallery counts, full-history progress and which Render variables are set (names only) ([`status.py`](status.py)). Where every secret lives and how to renew it: [`docs/secrets.md`](docs/secrets.md).
- **Privacy and terms:** `/privacy` and `/terms` (EN/ES), linked in the footer, required for the YouTube API audit. Optional `CONTACT_EMAIL` on Render adds a contact address.
- **Videos to YouTube (off by default):** the confirmed GroupMe videos are copied to the Trees In Space channel by the workflow **Upload to YouTube** (four times a day, a few per run: each upload costs 1600 of the 10,000 daily quota units), then the site plays them from YouTube ([`yt_upload.py`](yt_upload.py), migration `015_youtube_upload`). Turn on with the repository variable `YOUTUBE_AUTO_UPLOAD=1` and the secrets `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_UPLOAD_REFRESH_TOKEN` ([`get_youtube_token.py`](get_youtube_token.py), run once on your computer). Optional variables: `YT_PRIVACY` (public), `YT_MAX_PER_RUN` (3), `YT_MAX_ATTEMPTS` (3), `YT_MAX_MB` (2048). Until YouTube audits the API project every upload is forced to private: the job then stops, alerts #bot-alerts and waits for **Database** → `youtube-unlock`; `youtube-status` shows the lock and what is waiting. Audit and verification guide: [`docs/youtube-audit.md`](docs/youtube-audit.md).
- **Soundboard:** `/soundboard` (and `/api/soundboard`): the Welcome, the group's funny clips (Sounds tab) and one callout per Tree (Trees tab), with Random and Roll call. New funny clip: MP3 in `static/sounds/fx/` (mono, 64 kbps: `ffmpeg -i in.mp3 -ac 1 -b:a 64k out.mp3`) and a line in `soundboard.SOUNDS`. New name: `static/sounds/names/` and [`callouts.py`](callouts.py) (`soundboard.EXTRAS` for clips with no gamertag yet).
- **Player page:** `/player/<gamertag>` (spaces and capital letters do not matter) and `/api/player/<gamertag>`. Needs `DATABASE_URL` on Render. Windows and minimums: `PLAYER_*` variables. Links in GroupMe use `PUBLIC_URL` (default `https://treesinspace.net`). The player page also shows "nights played (30 days)".

### Game-night calendar (v2.0, Phase 3.5)

- **Pages:** `/calendar?month=YYYY-MM` (and `/api/calendar`) and `/night/<YYYY-MM-DD>` (and `/api/night/<date>`): who came (gamerpic, link to their page), W‑L‑T, the games, the leaders and that night's awards. Only who came is shown, never who did not. "Calendar" is in the top bar.
- **Data:** tables `game_nights` (one row per night: W‑L‑T, the recap as JSONB, when ggs was said, when the 6 am recap went out) and `night_attendance` (migration `004_game_nights`). [`nights.py`](nights.py) rebuilds them from the stored matches (never from Halo) after every ingestion and in the 6 am job, so the page and `ggs` always show the same numbers. Load the history with Actions → **Database** → `nights-backfill` (days = 90).
- **ggs the next day:** if tonight has no group games yet, `ggs` posts the most recent night that does, with its date in the title ("GGs — Fri Nov 27") and a link to its page.
- **6 am recap** ([`morning_ggs.py`](morning_ggs.py)): at `MORNING_RUN_UTC` (12:00 UTC = 06:00 Mexico City) the bot starts **Ingest matches** with `source=morning`; if the night had at least `MORNING_MIN_GAMES` group games (default 3) and nobody said ggs before 06:00, it posts the recap with the Night awards and one Most Wanted line. Turn it on with the repository variable `MORNING_GGS` = `1`; preview with **Database** → `morning-preview`. Never posted twice (`game_nights.auto_posted_at`), nothing after 10:00.

### Most Wanted data (v2.0, Phase 4)

- **Rivals are stored now:** every fetched match also saves its other human players (`rivals`, `match_rivals`, migration `005_rivals`); bots are left out. [`most_wanted.py`](most_wanted.py) counts an **encounter** when a rival was on the other team in a group game (same rule as `ggs`), with the record, the bounty (100 cR per encounter + 250 per game they won − 150 per game we won, never below 0) and their stats in those games.
- **Declared nemeses:** Google Sheets, sheet **"Most Wanted"**: columns `Gamertag`, `Alias`, `Notes`, `Declared by`, `Date` (Spanish headers work too). The night run and every backfill sync it and look up each gamertag. Everything in it is public on the site.
- **Earned (suggested):** 10+ encounters in the last 365 days (`WANTED_MIN_ENCOUNTERS`, `WANTED_DAYS`). The night run looks up the gamertag and gamerpic of rivals with 5+ encounters (a match only carries xuids).
- **Pages:** `/most-wanted` (and `/api/most-wanted`): old-west posters, the declared nemeses first, then the 12 earned rivals with the highest bounty and the rest in a compact list. `/blacklist` (and `/api/blacklist`): one dossier per declared nemesis (record, last 30 days, their K/D vs ours, reward trend, maps, modes, who faced them, last encounters with links to the night page). "Most Wanted" is in the top bar. Cached 10 minutes.
- **GroupMe:** `wanted!` answers with the top 5 bounties (⭐ = declared). The ggs recap and the 6 am recap add one "🎯 Most Wanted" line (up to 3 names) when a tracked rival played the group that night.
- **One year of history:** Actions → **Database** → `rivals-backfill` (production, days = 365). It only fetches the matches where 2+ members appear (solo games are skipped), newest first, and can be run again: it carries on where it stopped. It also rebuilds the calendar for that year. Then `wanted-preview` prints the board.

### Search, calendar filters, streaks and the monthly recap (v2.0)

- **Search box** in the top bar of every page ([`search.py`](search.py), `/api/search?q=...`): members, rivals (5+ encounters in group games or declared on the "Most Wanted" sheet, also by nickname), maps, modes and dates (`nov 27`, `2026-11-27`, `november 2026`, `2026`). Typos are fine (PostgreSQL `pg_trgm`), and case and spaces are ignored. Suggestions while typing; arrows + Enter, Esc closes, `/` jumps to the box.
- **Calendar filters** (kept in the URL, so the link can be shared): `player` (one, or two = the nights they played together), `rival` (only encounters), `map`, `mode`, `result=won|lost`, `min_games`. Nights that do not match are drawn dashed; the totals at the top only add the ones that do. `/api/calendar` takes the same parameters.
- **Year view:** `/calendar?year=2026`: the 12 months as a heat map (same scale as the month view), with the same filters. Click a day for its night, a month for the month view.
- **Streaks and attendance** ([`attendance.py`](attendance.py)): a streak is the group's game nights in a row a member came to; a night nobody played does not break it. The player page shows the current and longest streak and nights per month for the last year. The month view shows who came (nights and group games) and the **🌲 Iron Tree** (most nights; ties: more group games). Only who came, never who did not.
- **Monthly recap** ([`monthly_recap.py`](monthly_recap.py)): on the 1st the morning run posts last month to GroupMe (nights, games, W‑L‑T and win %, best and longest night, Iron Tree, most MVPs, longest active streak, most faced rival, link to the month). Turn it on with the repository variable `MONTHLY_RECAP` = `1`. If that run fails it retries the next mornings up to `MONTHLY_RECAP_MAX_DAY` (default 3). Never twice (`monthly_recaps` table). **Database** → `recap-preview` prints it; `recap-post` (production) posts a month by hand on any day. The month view shows the same recap once the month is over.
- **Data:** migration `006_search_streaks_recaps` enables `pg_trgm`, adds trigram indexes on rival gamertags, `night_games` (each night's group games with the group's team, filled from the stored recaps) and `monthly_recaps`.
- **Variables:** `MONTHLY_RECAP`, `MONTHLY_RECAP_MAX_DAY` (GitHub), `SEARCH_MIN_SIMILARITY` (default 0.3), `SEARCH_RIVAL_MIN_ENCOUNTERS` (default 5) (Render).

### Full match history (v2.0)

- **What:** every Halo Infinite match the members played, back to the game's launch (Nov 2021), so the calendar and search reach the group's whole Infinite history. [`history.py`](history.py), workflow **Full history**.
- **How:** `scan` pages each member's history once and queues the matches that still miss a member row; `fill` fetches the queue newest first. Both resume where the previous block stopped. Scheduled blocks of 45 minutes at 04:23, 07:23, 10:23, 13:23 and 15:23 Mexico City (the bot starts them, `HISTORY_RUN_UTC` on Render; GitHub's cron is the backup), only when the repository variable `HISTORY_BACKFILL` is `1`, and never during game time (18:00–04:00; a late block is cut short before 18:00). `fill` fetches 25 matches at a time (4 requests/s at most) and saves each batch in one transaction; `scan` pages 3 members at a time. The run that finishes posts a note to #bot-alerts; then the variable can be turned off.
- **Progress:** each run's job summary, or Actions → **Full history** → `status`.
- **One member:** Actions → **Database** → `member-history` (gamertag) pages only that member, Infinite and Halo 5, without `HISTORY_BACKFILL`; **Add member** runs it on its own. Use it after fixing a gamertag in the sheet. To find badly registered members: **Database** → `members-audit` (read only).
- **Tree since** (when each member joined the group, approximate): calculated with rule B of [`tree_since.py`](tree_since.py) and recomputed after `halo5-history`, `member-history` and every full-history block; **Database** → `tree-since` recomputes it by hand (`tree-since-report` compares the rules, read only). To correct a date, add an optional **"Tree since (override)"** column to the Members sheet and fill only that member's cell (`2018-11-24`, `2018-11` or `Nov 2018`); empty = calculated.
- **Rivals** are stored only for matches newer than `HISTORY_RIVALS_DAYS` (default 365). **Variables (GitHub):** `HISTORY_BACKFILL`, `HISTORY_BLOCK_MINUTES` (45), `HISTORY_RIVALS_DAYS` (365), `HISTORY_FILL_BATCH` (25), `HISTORY_SCAN_WORKERS` (3), `HISTORY_BLOCKS_PER_DAY` (5, only for the ETA).

## Challenges and technical decisions

- **Two Python runtimes.** The web service's dependencies ([`requirements.txt`](requirements.txt)) are pinned for an older Python, while SPNKr requires 3.11+. Instead of a risky full migration, the heavy logic moved to GitHub Actions with its own dependency file, and the bot only *triggers* it through the GitHub API. The result is a lightweight web bot plus serverless workers.
- **Halo API rate limits (HTTP 429).** Gamertag lookups were easily throttled. The fix added retry-with-backoff for 429 and 5xx responses, plus a shared XUID cache sheet so each player is looked up only once.
- **Data integrity.** The "record counts only with 5+ members" rule is enforced in code and is configurable. Heavies is classified by map and variant, and map names are normalized. A locale bug was also fixed: the sheet uses decimal commas, so `10,577` was being read as `10577`, and values are now read unformatted.
- **Secrets management.** Credentials are kept out of the repository (explicit [`.gitignore`](.gitignore)), the service-account key was rotated, and everything is injected from GitHub Secrets and Render environment variables.
- **Hands-off operations.** Every workflow has a *dry run* mode and timeouts, and the stats step runs even if the records step fails. Daily upkeep needs no one, and changes can be tested without touching real data.

## What it demonstrates

- **Automation and orchestration:** scheduled and on-demand GitHub Actions pipelines, including runs triggered from an external app via `workflow_dispatch`.
- **API integration:** four external services with different auth schemes (Microsoft/Xbox OAuth, Google service account, bot token, GitHub token).
- **Small-system design:** separation of web service, data layer and workers; caching; rate-limit handling; idempotency and dry runs.
- **Pipeline-as-code and configuration management:** versioned workflows, per-environment variables and centralized secrets.
- **Legacy refactoring:** the bot started in 2022 and was reorganized into modules in 2026 ([`sheets.py`](sheets.py), [`roles.py`](roles.py)), with pinned dependencies and new features.
- **AI-assisted development:** the 2026 modernization was designed and built in pair with Claude (Anthropic) as a coding agent, covering diagnosis, refactoring, new features and production debugging.

---

## Español

TreeBot es el bot y portal web de **Trees in Space**, una comunidad de jugadores de Halo Infinite en Xbox. Automatiza lo que antes se llevaba a mano en una hoja de cálculo: detecta récords del grupo a partir de las partidas reales, calcula estadísticas por jugador y rol, y las publica en una web pública y en el chat de GroupMe del grupo.

**Demo en vivo:** [récords](https://treebot-vunp.onrender.com) · [roles](https://treebot-vunp.onrender.com/roles)

### Stack tecnológico

| Capa | Tecnología |
|---|---|
| Lenguaje | Python 3.11 (bot web en Render y scripts de automatización) |
| Web / bot | Flask, Gunicorn, plantillas Jinja2 |
| Datos | Google Sheets (`gspread` + cuenta de servicio de Google Cloud) para miembros, roles y récords legibles; PostgreSQL en Neon (`psycopg` 3 + pool de conexiones) para el historial de partidas (v2.0) |
| APIs externas | Halo Infinite (API no oficial con [SPNKr](https://pypi.org/project/spnkr/)), Xbox Live (autenticación con una app de Microsoft Entra ID), GroupMe Bots API, GitHub REST API (`workflow_dispatch`) |
| Automatización | GitHub Actions (cron, ejecución manual y disparo por API) |
| Hosting | Render (servicio web, `Procfile` + Gunicorn) |
| Secretos | GitHub Secrets y variables de entorno de Render |

### Arquitectura

- **Bot web ([`app.py`](app.py), Flask en Render):** recibe los mensajes de GroupMe por webhook, responde comandos (récords, estadísticas personales, menú) y sirve las páginas públicas de récords y roles, además de endpoints JSON.
- **Capa de datos ([`sheets.py`](sheets.py)):** acceso único a Google Sheets con caché en memoria de 5 minutos; lo comparten el bot y los scripts.
- **Workers en GitHub Actions:** scripts que consultan la API de Halo y escriben en la hoja o en GroupMe: [`records_updater.py`](records_updater.py), [`player_stats_updater.py`](player_stats_updater.py), [`ggs_summary.py`](ggs_summary.py), [`add_member.py`](add_member.py).
- **Google Sheets:** fuente de verdad de miembros y roles, y vista legible de récords y estadísticas, además de una caché de identificadores de Xbox (XUIDs).
- **PostgreSQL en Neon (v2.0, [`db.py`](db.py)):** historial de partidas de cada miembro (una fila por miembro por partida, medallas en JSONB) y una foto diaria de su service record. Esquema en [`migrations/`](migrations), aplicado con [`migrate.py`](migrate.py); lo llena [`ingest.py`](ingest.py).

Los diagramas de arquitectura y del pipeline están en la sección en inglés.

### Flujo de datos

1. **Fuente: partidas de Halo Infinite** *(automático)*. Un workflow diario se autentica en Xbox Live y, con SPNKr, revisa las últimas partidas de matchmaking de cada miembro.
2. **Procesamiento** *(automático)*. Se filtran las partidas ganadas en Big Team Battle, Squad Battle y Heavies con al menos 5 miembros del grupo en el mismo equipo (regla de la comunidad). Cada resultado se compara con el récord vigente de ese mapa y modo (menor tiempo o mayor margen en Slayer). En la misma ejecución se calcula el historial de por vida de cada jugador.
3. **Almacenamiento** *(automático)*. Los récords nuevos se escriben en Google Sheets y el anterior pasa a "Good Times". Las estadísticas se guardan en una hoja propia y los XUIDs se guardan en caché para no repetir búsquedas.
4. **Datos manuales**. Los miembros se dan de alta con un workflow manual (gamertag de entrada) y los roles de cada jugador (Roamer, Anchor, Objective, Driver) se marcan con casillas en la hoja.
5. **Publicación** *(automático, bajo demanda)*. El bot lee la hoja (con caché) y la muestra en la web pública (récords, página de roles con tablas ordenables), en endpoints JSON (`/api/records`, `/api/roles`) y como respuesta a los comandos de GroupMe.
6. **Resumen de la noche** *(bajo demanda y a las 6 am)*. Cuando alguien escribe `ggs` en el chat, el bot dispara un workflow que publica el resumen de esta noche (o, al día siguiente, de la última noche que jugó el grupo): marcador W‑L, lista de partidas, líderes por partida y el link a la página de esa noche. Si nadie dijo ggs, el bot lo publica solo a las 6 am de CDMX.
7. **Premios nocturnos y páginas por jugador** *(automático, v2.0)*. A las 02:47 de CDMX el bot arranca la ingesta de la noche, que después calcula y guarda los Night awards (MVP, most improved, best duo) desde la base de datos. Ya no son un post aparte: salen dentro de la respuesta a `ggs` o del resumen de las 6 am, así el grupo recibe un solo mensaje por noche. Cada miembro tiene su página en `/player/<gamertag>` con su tendencia de 30 días, mejores duos y mapas fuertes y débiles.
8. **Calendario de noches de juego** *(automático, v2.0)*. `/calendar` marca cada noche que jugó el grupo (más verde = más partidas); `/night/<fecha>` muestra quién vino, las partidas, los líderes y los premios de esa noche.

### CI/CD con GitHub Actions

| Workflow | Disparador | Qué hace | Qué produce |
|---|---|---|---|
| [**Update Halo records**](.github/workflows/update-records.yml) | `schedule` (cron diario, 00:17 hora de CDMX) y `workflow_dispatch` con opción *dry run* | Paso 1: busca récords nuevos del grupo. Paso 2 (corre aunque falle el 1): calcula estadísticas por jugador y ordena la hoja de roles por última partida | Hojas de récords, estadísticas y roles actualizadas; aviso opcional en GroupMe |
| [**GGs summary**](.github/workflows/ggs.yml) | `workflow_dispatch`: lo dispara el bot por la API de GitHub o se corre a mano (horas hacia atrás, *dry run*) | Guarda las partidas que falten, recalcula las noches y publica el resumen de esta noche (o de la última que se jugó) con la fecha y el link a `/night/<fecha>` | Mensaje en GroupMe. Usa `concurrency` para no encimar ejecuciones; el bot aplica un *cooldown* de 5 min |
| [**Add member**](.github/workflows/add-member.yml) | `workflow_dispatch` (gamertag como entrada) | Valida el gamertag contra Xbox, agrega al miembro y guarda su historial de partidas (90 días al momento y luego todo su historial de Infinite y Halo 5) | Nueva fila en la hoja de miembros; sus partidas en la base de datos |
| [**Ingest matches**](.github/workflows/ingest.yml) | Lo arranca el bot a las 02:47 (`source=night`) y a las 06:00 de CDMX (`source=morning`); `schedule` 22:47, 02:47 y 06:00 de respaldo; manual | Guarda en Postgres las partidas nuevas de los miembros (también lo hacen el job diario y cada `ggs`) y recalcula las noches. Una corrida `night` guarda después los Night awards si `NIGHT_AWARDS=1` (sin publicar); una `morning` publica el resumen, con los premios, si nadie dijo ggs, la noche tuvo 3 o más partidas del grupo y `MORNING_GGS=1` | Filas nuevas en `matches` / `match_players` / `game_nights`; posts en GroupMe |
| [**Database**](.github/workflows/database.yml) | Manual (tarea + rama de Neon `dev` o `production`) | `status`, `migrate`, `import-sheets` (una sola vez), `backfill`, `nights-backfill`, `awards-preview`, `morning-preview` | Esquema y datos en Neon; premios y resúmenes impresos en el log |
| [**Tests**](.github/workflows/tests.yml) | Cada pull request y cada push a `master` | Corre las pruebas de `pytest` | Check de aprobado/fallido en el PR |

Todos corren en `ubuntu-latest` con Python 3.11, dependencias fijadas ([`requirements-updater.txt`](requirements-updater.txt)) y credenciales desde GitHub Secrets. El bot web se aloja por separado en Render.

### Operación (v2.0)

La versión 2.0 está en desarrollo; ver [CHANGELOG.md](CHANGELOG.md). Lo que mantiene el sistema en pie:

- **Salud:** `GET /health` devuelve JSON (versión, Python, tiempo encendido y qué funciones están configuradas). `GET /health?deep=1` también revisa Google Sheets. Un monitor externo hace ping a `/health` cada 5 minutos, lo que además mantiene despierta la instancia gratuita de Render.
- **Jobs diarios a tiempo:** el bot arranca **Update Halo records** a las 00:17 e **Ingest matches** a las 02:47 (noche, con los premios) y a las 06:00 de CDMX (mañana, con el resumen de las 6 am) por la API de GitHub ([`scheduler.py`](scheduler.py)). El cron de GitHub queda solo como respaldo (suele llegar 8–12 horas tarde).
- **Alertas:** las fallas llegan al canal privado de Discord `#bot-alerts` ([`alerts.py`](alerts.py)): workflows fallidos, errores de login en Halo, errores de Sheets y caídas del bot.
- **Renovación del token de Halo:** [`halo_auth.py`](halo_auth.py) guarda en el secreto `HALO_REFRESH_TOKEN` el token nuevo que Microsoft devuelve en cada inicio de sesión, así que ya no caduca a los ~90 días. Si algún día falla el login, corre `python get_halo_token.py` y actualiza el secreto.
- **Secreto del webhook:** si `WEBHOOK_TOKEN` está definido en Render, la URL de callback de GroupMe debe terminar en `?token=<valor>`.
- **Configuración:** todas las variables de entorno están en [`.env.example`](.env.example).
- **Pruebas:** `pip install -r requirements.txt -r requirements-updater.txt pytest` y `python -m pytest`. Las pruebas de base de datos necesitan un Postgres local desechable en `TEST_DATABASE_URL` (CI levanta uno); sin él se saltan. Nunca lo apuntes a Neon: las pruebas borran el esquema.

#### Base de datos (v2.0)

- **Conexión:** `DATABASE_URL` (cadena *pooled* de Neon, host con `-pooler`). En GitHub Actions el secreto se llama `NEON_PROD_POOLER` y los workflows lo mapean (`env: DATABASE_URL: ${{ secrets.NEON_PROD_POOLER }}`); en Render la variable se llama `DATABASE_URL`. Sin ella todo funciona como en la v1. Se fuerza `sslmode=require` y se apagan los *prepared statements* (PgBouncer).
- **Migraciones:** archivos `.sql` numerados en [`migrations/`](migrations). `python migrate.py` aplica los que falten (cada uno en una transacción, registrado en `schema_migrations`, se puede correr de nuevo sin problema); `--status` los lista. Los workflows lo corren antes de usar la DB. Nunca edites un archivo ya aplicado: agrega `002_...sql`.
- **Ingesta** ([`ingest.py`](ingest.py)): lee el historial de cada miembro, pregunta a la DB qué filas (partida, miembro) ya existen y solo pide a Halo las partidas que faltan. Corre en el job diario, a las 22:47, 02:47 y 06:00 de CDMX y en cada `ggs`. Después de cada corrida se recalculan las noches que tocó.
- **Agregar miembros:** corre **Add member** como siempre; también guarda su historial. Quien aparece por primera vez en la hoja de miembros (o regresa) recibe `INGEST_NEW_MEMBER_DAYS` (30) días de historial en la siguiente ingesta. A quien se quita de la hoja se le marca `active = false` y conserva su historial.
- **Primera puesta en producción:** Actions → **Database** → `migrate` (production), luego `import-sheets` (copia "XUIDs" y "Player Stats") y luego `backfill` con los días a cargar.
- **Horario del sitio:** 6 pm - 3 am, hora de CDMX (`SITE_HOURS`, `off` = siempre abierto). Las visitas leen copias guardadas de las páginas (`still.py`), que se renuevan cuando un trabajo o una subida escribe algo; fuera de horario llevan además un botón "Wake the site". Pasos del CDN: `docs/cdn.md`. Así Neon puede dormir; el bot y los trabajos no cambian.
- **Si la DB no responde:** récords, stats y roles siguen funcionando con Sheets; `ggs` vuelve a pedir todo a Halo; las fotos diarias se saltan; llega una alerta a `#bot-alerts`. `GET /health?deep=1` muestra `database` y la última ingesta.

#### Premios nocturnos y páginas por jugador (v2.0)

- **Activar los premios:** GitHub → Settings → Secrets and variables → Actions → Variables → `NIGHT_AWARDS` = `1`. Antes puedes ver cualquier noche con Actions → **Database** → `awards-preview` (production); solo imprime.
- **Cuándo:** el bot arranca **Ingest matches** con `source=night` a la hora de `NIGHT_RUN_UTC` (08:47 UTC = 02:47 de CDMX; el grupo juega hasta ~2 am). Una noche va de 16:00 a 10:00 de CDMX ([`nights.py`](nights.py), la única definición para premios, ggs y calendario); antes de las 16:00 cuenta la noche anterior. La corrida de la noche solo los guarda (tabla `night_awards`, que leen la página de la noche y el resumen mensual); se publican dentro de la respuesta a `ggs` o del resumen de las 6 am, nunca solos. `python awards.py --post` conserva el post aparte para una corrida manual.
- **Reglas:** partidas del grupo = 2 o más miembros en el mismo equipo (como `ggs`). MVP y most improved piden max(3, la mitad de las partidas del grupo) esa noche; most improved pide 10 o más partidas en los 30 días anteriores; best duo pide 5 o más partidas juntos y al menos 50 % de victorias. Se ajustan con las variables `AWARDS_*` de [`.env.example`](.env.example).
- **Página de miembros:** `/members` (y `/api/members`): todos los miembros con su foto de Xbox (gamerpic) y sus tags de rol; siempre enlazada desde la barra superior. Cada ingesta guarda las fotos en `players.gamerpic` (migración `003_gamerpics`); sin foto la tarjeta muestra las iniciales.
- **Portada:** `/` (y `/api/home`): la última noche jugada, el calendario del mes, el top 3 de Most Wanted y los Trees; solo lee la base de datos. Los récords viven en `/records`.
- **Trees Roots:** `/roots` (y `/api/roots`): la historia del grupo en Halo Infinite (años, cuándo se sumó cada Tree, hitos, noches por Tree por año). Crece mientras corre el historial completo.
- **Galería:** `/media` (y `/api/media`; `/clips` y `/api/clips` siguen funcionando) — clips y, pronto, capturas de las noches de Halo, con filtros por juego (solo Halo Infinite, MCC y Halo 5), Tree, tag, tipo y mes. Hoy todo viene del canal de YouTube de Trees in Space, leído de su feed RSS (sin llave de API). Pon `YOUTUBE_CHANNEL_ID` (empieza con `UC`) en Render y como variable de repo en GitHub; sin ella la página dice "Coming soon". Cada corrida de **Ingest matches** y cada ggs leen el feed ([`clips.py`](clips.py); la migración `013_media` pasó los clips a la tabla `media` con juegos, tags y momentos). Al subir: escribe los gamertags en el título o la descripción, `#tags` para etiquetas, "Halo 5" o "MCC" para el juego (si no, un video ligado a una noche con partidas del grupo es Halo Infinite), y `#night AAAA-MM-DD` si lo subes otro día; marca "no es contenido para niños" y deja activada la inserción. Lo nuevo sale en una línea del siguiente ggs / resumen de las 6 am. Para sincronizar ya: **Database** → `clips-sync`.
- **Subidas desde GroupMe:** manda una foto o video con `subir!` (o `upload!` en inglés) en el mismo mensaje; opcional: título, @menciones, `noche <fecha>`, `juego <infinite|mcc|halo 5>`, `#tags`. El bot responde con un resumen y un código; `confirmar!` lo publica (antes no es público), `cancelar!` lo descarta y responder al resumen lo corrige; a las 24 h vence. Las fotos se guardan en Cloudflare R2 como WebP comprimido ([`uploads.py`](uploads.py), [`r2.py`](r2.py); variables en `.env.example`).
- **Privacidad y términos:** `/privacy` y `/terms` (EN/ES), enlazados en el pie de página, necesarios para la auditoría de la API de YouTube. `CONTACT_EMAIL` en Render (opcional) agrega un correo de contacto.
- **Videos a YouTube (apagado por defecto):** los videos de GroupMe confirmados se copian al canal Trees In Space con el workflow **Upload to YouTube** (cuatro veces al día, pocos por corrida: cada subida gasta 1600 de las 10,000 unidades diarias de cuota) y luego el sitio los reproduce desde YouTube ([`yt_upload.py`](yt_upload.py), migración `015_youtube_upload`). Se enciende con la variable de repo `YOUTUBE_AUTO_UPLOAD=1` y los secretos `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_UPLOAD_REFRESH_TOKEN` ([`get_youtube_token.py`](get_youtube_token.py), se corre una vez en tu compu). Variables opcionales: `YT_PRIVACY` (public), `YT_MAX_PER_RUN` (3), `YT_MAX_ATTEMPTS` (3), `YT_MAX_MB` (2048). Mientras YouTube no audite el proyecto de la API, toda subida queda forzada a privada: el job se detiene, avisa en #bot-alerts y espera a **Database** → `youtube-unlock`; `youtube-status` muestra el candado y lo pendiente. Guía de auditoría y verificación: [`docs/youtube-audit.md`](docs/youtube-audit.md).
- **Soundboard:** `/soundboard` (y `/api/soundboard`): el Welcome, los clips graciosos del grupo (pestaña Sounds) y un nombre por Tree (pestaña Trees), con Random y Roll call. Clip gracioso nuevo: MP3 en `static/sounds/fx/` (mono, 64 kbps: `ffmpeg -i in.mp3 -ac 1 -b:a 64k out.mp3`) y una línea en `soundboard.SOUNDS`. Nombre nuevo: `static/sounds/names/` y [`callouts.py`](callouts.py) (`soundboard.EXTRAS` para clips sin gamertag aún).
- **Página por jugador:** `/player/<gamertag>` (no importan espacios ni mayúsculas) y `/api/player/<gamertag>`. Necesita `DATABASE_URL` en Render. Ventanas y mínimos: variables `PLAYER_*`. Los enlaces en GroupMe usan `PUBLIC_URL` (por defecto `https://treesinspace.net`). La página del jugador muestra también "nights played (30 days)".

#### Calendario de noches de juego (v2.0, Fase 3.5)

- **Páginas:** `/calendar?month=YYYY-MM` (y `/api/calendar`) y `/night/<YYYY-MM-DD>` (y `/api/night/<fecha>`): quién vino (gamerpic, link a su página), W‑L‑T, las partidas, los líderes y los premios de esa noche. Solo se muestra quién vino, nunca quién faltó. "Calendar" está en la barra superior.
- **Datos:** tablas `game_nights` (una fila por noche: W‑L‑T, el resumen en JSONB, cuándo se dijo ggs y cuándo salió el resumen de las 6 am) y `night_attendance` (migración `004_game_nights`). [`nights.py`](nights.py) las reconstruye desde las partidas guardadas (nunca desde Halo) después de cada ingesta y en el job de las 6 am, así la página y `ggs` siempre muestran lo mismo. Para cargar el historial: Actions → **Database** → `nights-backfill` (days = 90).
- **ggs al día siguiente:** si esta noche todavía no hay partidas del grupo, `ggs` publica la noche más reciente que sí tuvo, con la fecha en el título ("GGs — Fri Nov 27") y el link a su página.
- **Resumen de las 6 am** ([`morning_ggs.py`](morning_ggs.py)): a la hora de `MORNING_RUN_UTC` (12:00 UTC = 06:00 de CDMX) el bot arranca **Ingest matches** con `source=morning`; si la noche tuvo al menos `MORNING_MIN_GAMES` partidas del grupo (por defecto 3) y nadie dijo ggs antes de las 06:00, publica el resumen con los Night awards y una línea de Most Wanted. Se activa con la variable de repo `MORNING_GGS` = `1`; vista previa con **Database** → `morning-preview`. Nunca se publica dos veces (`game_nights.auto_posted_at`) ni después de las 10:00.

#### Datos de Most Wanted (v2.0, Fase 4)

- **Ahora se guardan los rivales:** cada partida que se pide guarda también a los demás jugadores humanos (`rivals`, `match_rivals`, migración `005_rivals`); los bots no. [`most_wanted.py`](most_wanted.py) cuenta un **encuentro** cuando un rival estuvo en el otro equipo en una partida del grupo (misma regla que `ggs`), con el récord, la recompensa (100 cR por encuentro + 250 por cada partida que ganó − 150 por cada una que ganamos, nunca menos de 0) y sus stats en esas partidas.
- **Némesis declarados:** Google Sheets, hoja **"Most Wanted"**: columnas `Gamertag`, `Apodo`, `Notas`, `Declarado por`, `Fecha` (también en inglés). La corrida de la noche y cada backfill la sincronizan y buscan cada gamertag. Todo lo que se escriba ahí es público en el sitio.
- **Ganados (sugeridos):** 10 o más encuentros en los últimos 365 días (`WANTED_MIN_ENCOUNTERS`, `WANTED_DAYS`). La corrida de la noche busca el gamertag y la foto de los rivales con 5 o más encuentros (una partida solo trae xuids).
- **Páginas:** `/most-wanted` (y `/api/most-wanted`): carteles del viejo oeste, primero los némesis declarados y luego los 12 ganados con más recompensa; el resto en una lista compacta. `/blacklist` (y `/api/blacklist`): un expediente por cada némesis declarado (récord, últimos 30 días, su K/D contra el nuestro, tendencia de la recompensa, mapas, modos, quién lo enfrentó y los últimos encuentros con link a la página de la noche). "Most Wanted" está en la barra superior. Caché de 10 minutos.
- **GroupMe:** `wanted!` responde con el top 5 de recompensas (⭐ = declarado). El resumen de ggs y el de las 6 am agregan una línea "🎯 Most Wanted" (hasta 3 nombres) cuando un rival del tablero jugó contra el grupo esa noche.
- **Un año de historial:** Actions → **Database** → `rivals-backfill` (production, days = 365). Solo pide las partidas donde aparecen 2 o más miembros (las partidas en solitario se saltan), de la más nueva a la más vieja, y se puede correr otra vez: sigue donde se quedó. También reconstruye el calendario de ese año. Después `wanted-preview` imprime el tablero.

#### Búsqueda, filtros del calendario, rachas y resumen mensual (v2.0)

- **Caja de búsqueda** en la barra superior de todas las páginas ([`search.py`](search.py), `/api/search?q=...`): miembros, rivales (5+ encuentros en partidas del grupo o declarados en la hoja "Most Wanted", también por apodo), mapas, modos y fechas (`nov 27`, `2026-11-27`, `november 2026`, `2026`). Tolera errores de dedo (`pg_trgm` de PostgreSQL) e ignora mayúsculas y espacios. Sugerencias mientras escribes; flechas + Enter, Esc cierra, `/` salta a la caja.
- **Filtros del calendario** (en la URL, para compartir el link): `player` (uno, o dos = las noches en que jugaron juntos), `rival` (solo encuentros), `map`, `mode`, `result=won|lost`, `min_games`. Las noches que no cumplen se dibujan punteadas; los totales de arriba solo suman las que sí. `/api/calendar` acepta los mismos parámetros.
- **Vista por año:** `/calendar?year=2026`: los 12 meses como mapa de calor (misma escala que la vista de mes), con los mismos filtros. Clic en un día lleva a su noche; en un mes, a la vista de mes.
- **Rachas y asistencia** ([`attendance.py`](attendance.py)): una racha son las noches del grupo seguidas a las que vino un miembro; una noche en que nadie jugó no la rompe. La página de jugador muestra la racha actual, la más larga y las noches por mes del último año. La vista de mes muestra quién vino (noches y partidas del grupo) y el **🌲 Iron Tree** (más noches; desempate: más partidas del grupo). Solo quién vino, nunca quién faltó.
- **Resumen mensual** ([`monthly_recap.py`](monthly_recap.py)): el día 1 la corrida de la mañana publica el mes anterior en GroupMe (noches, partidas, W‑L‑T y % de victorias, mejor noche y noche más larga, Iron Tree, más MVPs, racha activa más larga, rival más enfrentado, link al mes). Se activa con la variable de repo `MONTHLY_RECAP` = `1`. Si esa corrida falla, se reintenta las mañanas siguientes hasta `MONTHLY_RECAP_MAX_DAY` (default 3). Nunca dos veces (tabla `monthly_recaps`). **Database** → `recap-preview` lo imprime; `recap-post` (production) publica un mes a mano cualquier día. La vista de mes muestra el mismo resumen cuando el mes ya terminó.
- **Datos:** la migración `006_search_streaks_recaps` activa `pg_trgm`, agrega índices de trigramas para los gamertags de rivales, `night_games` (las partidas del grupo de cada noche con el equipo del grupo, llenada desde los resúmenes guardados) y `monthly_recaps`.
- **Variables:** `MONTHLY_RECAP`, `MONTHLY_RECAP_MAX_DAY` (GitHub), `SEARCH_MIN_SIMILARITY` (default 0.3), `SEARCH_RIVAL_MIN_ENCOUNTERS` (default 5) (Render).

#### Historial completo de partidas (v2.0)

- **Qué:** todas las partidas de Halo Infinite de los miembros, desde el lanzamiento del juego (nov 2021), para que el calendario y la búsqueda lleguen a toda la historia del grupo en Infinite. [`history.py`](history.py), workflow **Full history**.
- **Cómo:** `scan` recorre una sola vez el historial de cada miembro y pone en cola las partidas a las que les falta la fila de un miembro; `fill` baja la cola de la más nueva a la más vieja. Los dos siguen donde se quedó el bloque anterior. Bloques programados de 45 minutos a las 04:23, 07:23, 10:23, 13:23 y 15:23 (hora de CDMX; los arranca el bot, `HISTORY_RUN_UTC` en Render; el cron de GitHub queda de respaldo), solo si la variable de repo `HISTORY_BACKFILL` vale `1`, y nunca en horario de juego (18:00–04:00; un bloque que llega tarde se recorta para acabar antes de las 18:00). `fill` baja 25 partidas a la vez (máximo 4 peticiones/s) y guarda cada lote en una sola transacción; `scan` recorre 3 miembros a la vez. La corrida que termina avisa en #bot-alerts; después se puede apagar la variable.
- **Avance:** el resumen de cada corrida, o Actions → **Full history** → `status`.
- **Un solo miembro:** Actions → **Database** → `member-history` (gamertag) recorre solo a ese miembro, Infinite y Halo 5, sin `HISTORY_BACKFILL`; **Add member** lo corre solo. Úsalo después de corregir un gamertag en la hoja. Para encontrar miembros mal registrados: **Database** → `members-audit` (solo lectura).
- **Tree since** (cuándo entró cada miembro al grupo, aproximado): se calcula con la regla B de [`tree_since.py`](tree_since.py) y se recalcula después de `halo5-history`, `member-history` y cada bloque del historial completo; **Database** → `tree-since` lo recalcula a mano (`tree-since-report` compara las reglas, solo lectura). Para corregir una fecha, agrega una columna opcional **"Tree since (override)"** en la hoja Members y llena solo la celda de esa persona (`2018-11-24`, `2018-11` o `Nov 2018`); vacía = calculada.
- **Rivales:** solo se guardan para partidas de menos de `HISTORY_RIVALS_DAYS` días (default 365). **Variables (GitHub):** `HISTORY_BACKFILL`, `HISTORY_BLOCK_MINUTES` (45), `HISTORY_RIVALS_DAYS` (365), `HISTORY_FILL_BATCH` (25), `HISTORY_SCAN_WORKERS` (3), `HISTORY_BLOCKS_PER_DAY` (5, only for the ETA).

### Retos y decisiones técnicas

- **Dos runtimes de Python.** Las dependencias del servicio web ([`requirements.txt`](requirements.txt)) están fijadas para un Python antiguo, y SPNKr requiere 3.11 o superior. En vez de una migración completa y riesgosa, la lógica pesada se movió a GitHub Actions con su propio archivo de dependencias, y el bot solo la *dispara* por la API de GitHub. Resultado: un bot web ligero y workers sin servidor.
- **Límites de la API de Halo (HTTP 429).** La búsqueda de gamertags se saturaba con facilidad. Se agregaron reintentos con pausa para 429 y 5xx, y una hoja de caché de XUIDs que comparten todos los scripts, de modo que cada jugador se busca una sola vez.
- **Integridad de los datos.** La regla "récord válido solo con 5 o más miembros" está en código y es configurable. Heavies se clasifica por mapa y variante, y los nombres de mapas se normalizan. Además se corrigió un error de configuración regional: la hoja usa coma decimal y `10,577` se leía como `10577`, por lo que ahora se leen valores sin formato.
- **Gestión de secretos.** Las credenciales se mantienen fuera del repositorio ([`.gitignore`](.gitignore) explícito), se rotó la llave de la cuenta de servicio y todo se inyecta desde GitHub Secrets y variables de entorno de Render.
- **Operación sin intervención.** Cada workflow tiene modo *dry run* y *timeouts*, y el paso de estadísticas corre aunque falle el de récords. El mantenimiento diario no requiere a nadie y los cambios se pueden probar sin tocar datos reales.

### Lo que demuestra

- **Automatización y orquestación:** pipelines programados y bajo demanda en GitHub Actions, incluido el disparo desde una app externa vía `workflow_dispatch`.
- **Integración de APIs:** cuatro servicios externos con distintos esquemas de autenticación (OAuth de Microsoft/Xbox, cuenta de servicio de Google, token de bot y token de GitHub).
- **Diseño de sistemas pequeños:** separación entre servicio web, capa de datos y workers; caché; manejo de *rate limits*; idempotencia y *dry runs*.
- **Pipeline-as-code y gestión de configuración:** workflows versionados, variables por entorno y secretos centralizados.
- **Refactorización de código heredado:** el bot nació en 2022 y en 2026 se reorganizó en módulos ([`sheets.py`](sheets.py), [`roles.py`](roles.py)), con dependencias fijadas y nuevas funciones.
- **Desarrollo asistido por IA:** la modernización de 2026 se diseñó e implementó en pareja con Claude (Anthropic) como agente de programación: diagnóstico, refactor, nuevas funciones y depuración en producción.
