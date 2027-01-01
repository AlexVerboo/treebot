"""/media (was /clips): the gallery of clips and captures (clips.py, migrations 012-013)."""

import asyncio
import datetime as dt

import app as bot
import calendar_page
import clips
import home
import ingest
import morning_ggs
import nights
import player_page
from fakes import FakeHalo, match

CHANNEL = "UCrRNxAhNXNXqqWz25_7-fVA"
A, B = "2533274800000001", "2533274800000002"
MEMBERS = {A: "Hidan MX", B: "Dark Samurai112"}
T = dt.datetime(2026, 11, 28, 3, 0, tzinfo=dt.timezone.utc)      # Nov 27, 9 pm CDMX
NIGHT = dt.date(2026, 11, 27)


def entry(vid, title, published, description=""):
    return f"""
 <entry>
  <id>yt:video:{vid}</id>
  <yt:videoId>{vid}</yt:videoId>
  <yt:channelId>{CHANNEL}</yt:channelId>
  <title>{title}</title>
  <link rel="alternate" href="https://www.youtube.com/watch?v={vid}"/>
  <published>{published}</published>
  <updated>{published}</updated>
  <media:group>
   <media:title>{title}</media:title>
   <media:thumbnail url="https://i2.ytimg.com/vi/{vid}/hqdefault.jpg" width="480" height="360"/>
   <media:description>{description}</media:description>
  </media:group>
 </entry>"""


def feed(*entries):
    return ("""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/"
      xmlns="http://www.w3.org/2005/Atom">
 <title>Trees In Space</title>""" + "".join(entries) + "\n</feed>").encode()


FEED = feed(
    entry("vid00000001", "HidanMX no-scope on Streets", "2026-11-28T05:10:00+00:00",
          "Insane one. @DarkSamurai112 got the assist"),
    entry("vid00000002", "Warthog fail", "2026-11-30T20:00:00+00:00",
          "Uploaded late.\n#night 2026-11-27"),
    entry("vid00000003", "Random montage", "2026-12-02T20:00:00+00:00", "no tags here"),
)


# ==============================
# Pure
# ==============================
def test_parse_feed():
    rows = clips.parse_feed(FEED)
    assert [r["video_id"] for r in rows] == ["vid00000001", "vid00000002", "vid00000003"]
    assert rows[0]["title"] == "HidanMX no-scope on Streets"
    assert rows[0]["published_at"] == dt.datetime(2026, 11, 28, 5, 10, tzinfo=dt.timezone.utc)
    assert rows[0]["thumbnail_url"].endswith("/vid00000001/hqdefault.jpg")
    assert "#night 2026-11-27" in rows[1]["description"]
    assert clips.parse_feed(feed()) == []


def test_channel_id_from_env(monkeypatch):
    monkeypatch.delenv("YOUTUBE_CHANNEL_ID", raising=False)
    assert clips.channel_id() is None
    monkeypatch.setenv("YOUTUBE_CHANNEL_ID", f"https://www.youtube.com/channel/{CHANNEL}")
    assert clips.channel_id() == CHANNEL
    assert clips.channel_url() == f"https://www.youtube.com/channel/{CHANNEL}"


def test_explicit_night_and_candidate():
    assert clips.explicit_night("gg\n#night 2026-11-27") == NIGHT
    assert clips.explicit_night("night: 2026-11-27") == NIGHT
    assert clips.explicit_night("#Night=2026-11-27") == NIGHT
    assert clips.explicit_night("last night 2026-11-27 was fun") is None
    assert clips.explicit_night("#night 2026-02-31") is None
    # Saturday 2 pm CDMX still belongs to Friday night; Saturday 6 pm to Saturday night
    sat_2pm = dt.datetime(2026, 11, 28, 20, 0, tzinfo=dt.timezone.utc)
    assert clips.night_candidate("t", "", sat_2pm) == NIGHT
    assert clips.night_candidate("t", "", sat_2pm + dt.timedelta(hours=4)) == dt.date(2026, 11, 28)
    assert clips.night_candidate("t", "#night 2026-11-20", sat_2pm) == dt.date(2026, 11, 20)


def test_find_players():
    pats = clips.player_patterns([(1, "Hidan MX"), (2, "Dark Samurai112"), (3, "Al"),
                                  (4, "Cam"), (5, "hidanmx")])
    assert clips.find_players("hidanmx clutch", pats) == [1]
    assert clips.find_players("HIDAN  MX and @DarkSamurai112", pats) == [1, 2]
    assert clips.find_players("Dark Samurai 112!", pats) == [2]
    assert clips.find_players("Cam's flag run", pats) == [4]
    assert clips.find_players("camera angle, Al", pats) == []      # glued letters; 2-char name


def test_recap_and_page_without_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("YOUTUBE_CHANNEL_ID", raising=False)
    clips.clear_cache()
    assert clips.recap_lines() == []
    assert clips.sync(fetch=lambda cid: FEED) == {"status": "off"}
    data, status = clips.page_data()
    assert status == 200 and data["coming_soon"]
    client = bot.app.test_client()
    old = client.get("/clips?player=Hidan%20MX")
    assert old.status_code == 301 and old.headers["Location"].endswith("/media?player=Hidan%20MX")
    page = client.get("/media")
    assert page.status_code == 200 and b"Coming soon" in page.data
    monkeypatch.setenv("YOUTUBE_CHANNEL_ID", CHANNEL)
    clips.clear_cache()
    assert client.get("/api/clips").status_code == 503


# ==============================
# With the database
# ==============================
def _store_night():
    """Two group games on the night of Nov 27 (Hidan MX + Dark Samurai112)."""
    hist = {x: [] for x in MEMBERS}
    for n in (1, 2):
        m = match(n, T + dt.timedelta(minutes=30 * n), [(A, 0, "win", 10), (B, 0, "win", 8)])
        for x in MEMBERS:
            hist[x].insert(0, m)
    asyncio.run(ingest.run(FakeHalo(hist), MEMBERS, days=3650))


def _sync(monkeypatch, xml=FEED):
    monkeypatch.setenv("YOUTUBE_CHANNEL_ID", CHANNEL)
    return clips.sync(fetch=lambda cid: xml)


def test_sync_links_players_and_nights(database, monkeypatch):
    _store_night()
    result = _sync(monkeypatch)
    assert result["status"] == "ok" and len(result["new"]) == 3
    rows = {r[0]: r for r in database.clip_texts()}
    a, b = int(A), int(B)
    assert rows["vid00000001"][4] == NIGHT and rows["vid00000001"][5] == sorted([a, b])
    assert rows["vid00000002"][4] == NIGHT and rows["vid00000002"][5] == []   # #night tag
    assert rows["vid00000003"][4] is None                                     # no games that night
    # Second sync: nothing new, nothing changes
    again = _sync(monkeypatch)
    assert again["new"] == [] and again["relinked"] == 0


def test_hidden_when_it_leaves_the_feed(database, monkeypatch):
    _sync(monkeypatch)
    # Video 2 made private: the feed (< 15 videos, so complete) no longer has it
    smaller = feed(entry("vid00000001", "HidanMX no-scope on Streets", "2026-11-28T05:10:00+00:00"),
                   entry("vid00000003", "Random montage", "2026-12-02T20:00:00+00:00"))
    assert _sync(monkeypatch, smaller)["hidden"] == 1
    assert [c["video_id"] for c in database.clips()] == ["vid00000003", "vid00000001"]
    # An empty feed (YouTube hiccup) hides nothing
    assert _sync(monkeypatch, feed())["hidden"] == 0
    # Back in the feed: visible again
    _sync(monkeypatch)
    assert len(database.clips()) == 3


def test_recap_line_and_announce(database, monkeypatch):
    _sync(monkeypatch, feed(entry("vid00000001", "HidanMX no-scope", "2026-11-28T05:10:00+00:00")))
    assert clips.recap_lines() == ["🎬 New clip: HidanMX no-scope → https://treesinspace.net/media"]
    _sync(monkeypatch)
    line = clips.recap_lines()
    assert line == ["🎬 3 new clips → https://treesinspace.net/media"]
    assert clips.after_post("no clips line here", dt.datetime.now(dt.timezone.utc)) == 0
    built = dt.datetime.now(dt.timezone.utc)
    assert clips.after_post("GGs\n" + line[0], built) == 3
    assert clips.recap_lines() == []


def test_morning_recap_carries_and_marks_clips(database, monkeypatch):
    _store_night()
    _sync(monkeypatch)
    monkeypatch.setenv("MORNING_GGS", "1")
    monkeypatch.setenv("MORNING_MIN_GAMES", "1")
    sent = []
    now = dt.datetime(2026, 11, 28, 13, 0, tzinfo=dt.timezone.utc)      # 7 am CDMX
    assert morning_ggs.run(NIGHT, now=now, sender=sent.append) == "posted"
    assert "🎬 3 new clips → https://treesinspace.net/media" in sent[0]
    assert database.clips_pending() == []


def test_pages(database, monkeypatch):
    _store_night()
    _sync(monkeypatch)
    clips.clear_cache()
    calendar_page.clear_cache()
    player_page.clear_cache()
    home.clear_cache()
    client = bot.app.test_client()

    api = client.get("/api/clips").get_json()
    assert api["count"] == 3 and not api["coming_soon"]
    assert api["channel"] == f"https://www.youtube.com/channel/{CHANNEL}"
    assert api["clips"][0]["video_id"] == "vid00000003"
    assert api["trees"] == ["Dark Samurai112", "Hidan MX"]
    assert api["months"] == ["2026-12", "2026-11"]
    page = client.get("/media")
    assert page.status_code == 200 and b"vid00000001" in page.data
    assert client.get("/api/media").get_json()["count"] == 3

    player = client.get("/api/player/Dark%20Samurai112").get_json()
    assert [c["video_id"] for c in player["clips"]] == ["vid00000001"]
    night = client.get(f"/api/night/{NIGHT}").get_json()
    assert [c["video_id"] for c in night["clips"]] == ["vid00000002", "vid00000001"]
    cal = client.get("/api/calendar?month=2026-11").get_json()
    assert next(d for d in cal["days"] if d["date"] == NIGHT.isoformat())["clips"] == 2
    assert home.build()["clips"] == 3


# ==============================
# Gallery (013): tags, game, locks, migration of the 012 rows
# ==============================
GAMES = [{"slug": "halo-infinite", "aliases": ["halo infinite", "infinite", "hi"]},
         {"slug": "halo-mcc", "aliases": ["halo mcc", "mcc", "master chief collection",
                                          "coleccion jefe maestro", "la coleccion jefe maestro"]},
         {"slug": "halo-5", "aliases": ["halo 5", "halo5", "h5", "halo 5 guardians"]}]


def test_text_tags():
    assert clips.text_tags("Clutch #CTF win", "#night 2026-11-27 #ctf #Funny-moments #2") == [
        ("ctf", "CTF"), ("funny-moments", "Funny-moments")]
    assert clips.text_tags("no tags", "a#b c&#39;") == []


def test_game_from_text():
    assert clips.game_from_text("Old Halo 5 clip", GAMES) == "halo-5"
    assert clips.game_from_text("MCC night on Lockout", GAMES) == "halo-mcc"
    assert clips.game_from_text("Halo: la colección Jefe Maestro", GAMES) == "halo-mcc"
    assert clips.game_from_text("Halo Infinite CTF", GAMES) == "halo-infinite"
    assert clips.game_from_text("hi guys, infinite fun", GAMES) is None      # too vague
    assert clips.game_from_text("H5 snipes", GAMES) is None                    # 2 letters


def test_feed_videos_get_tags_and_game(database, monkeypatch):
    _store_night()
    xml = feed(entry("vid00000001", "HidanMX no-scope", "2026-11-28T05:10:00+00:00", "#Clutch #ctf"),
               entry("vid00000004", "Old Halo 5 snipe", "2026-12-02T20:00:00+00:00", "#snipe"),
               entry("vid00000003", "Random montage", "2026-12-02T20:00:00+00:00", "no tags"))
    _sync(monkeypatch, xml)
    clips.clear_cache()
    items = {c["video_id"]: c for c in bot.app.test_client().get("/api/media").get_json()["clips"]}
    assert [t["slug"] for t in items["vid00000001"]["tags"]] == ["clutch", "ctf"]
    assert items["vid00000001"]["game"] == "halo-infinite"     # linked to a night of group games
    assert items["vid00000004"]["game"] == "halo-5"            # named in the title
    assert items["vid00000003"]["game"] is None                # no night, no name: unknown
    assert items["vid00000001"]["kind"] == "youtube"
    data = clips.page_data()[0]
    assert {g["slug"] for g in data["games"]} == {"halo-infinite", "halo-5"}
    assert data["tags"][0] == {"slug": "clutch", "name": "Clutch", "count": 1}
    # What a person chose is never overwritten by the relink
    with database.connection() as conn:
        conn.execute("UPDATE media SET game = 'halo-mcc', game_locked = true, "
                     "night_date = '2026-11-20', night_locked = true WHERE video_id = 'vid00000001'")
    assert _sync(monkeypatch, xml)["relinked"] == 0
    row = {r[0]: r for r in database.clip_texts()}["vid00000001"]
    assert row[4] == dt.date(2026, 11, 20) and row[7] == "halo-mcc"


def test_migration_copies_012_clips(database):
    """013 copies the 012 rows: rebuild that state by hand and run the copy again."""
    import migrate
    _store_night()
    with database.connection() as conn:
        conn.execute("INSERT INTO clips (video_id, title, published_at, night_date, hidden, announced_at) "
                     "VALUES ('vidOLD000001', 'Old clip', '2026-11-28T05:00:00Z', '2026-11-27', false, now()), "
                     "('vidOLD000002', 'Hidden', '2026-11-28T06:00:00Z', NULL, true, NULL)")
        conn.execute("INSERT INTO clip_players (video_id, xuid) VALUES ('vidOLD000001', %s)", (int(A),))
        sql = dict((v, q) for v, q, _ in migrate.available())["013_media"]
        conn.execute(sql[sql.index("INSERT INTO media (kind"):])
    rows = {r[0]: r for r in database.clip_texts()}
    assert rows["vidOLD000001"][4] == NIGHT and rows["vidOLD000001"][5] == [int(A)]
    visible = [c["video_id"] for c in database.media_items()]
    assert "vidOLD000001" in visible and "vidOLD000002" not in visible
    assert database.clips_pending() == []          # announced_at copied: no repeat in the recap


def test_privacy_and_terms_pages(monkeypatch):
    client = bot.app.test_client()
    for path in ("/privacy", "/terms"):
        page = client.get(path)
        assert page.status_code == 200
        assert b"https://www.youtube.com/t/terms" in page.data
        assert b"https://policies.google.com/privacy" in page.data
        assert b'id="es"' in page.data
    monkeypatch.setenv("CONTACT_EMAIL", "trees@example.com")
    assert b"mailto:trees@example.com" in client.get("/privacy").data
    assert b'href="/terms"' in client.get("/privacy").data           # footer links on every page


# ---------- feed hiccups ----------
def _http_error(code):
    import requests
    resp = requests.Response()
    resp.status_code = code
    return requests.exceptions.HTTPError(f"{code} Server Error", response=resp)


def test_transient_errors():
    import requests
    assert clips.transient(_http_error(503)) and clips.transient(_http_error(404))
    assert clips.transient(_http_error(429)) and clips.transient(requests.exceptions.Timeout())
    assert not clips.transient(_http_error(400)) and not clips.transient(ValueError("bad xml"))


def test_fetch_feed_retries_only_passing_errors(monkeypatch):
    import requests
    calls, waits = [], []

    def fake_get(url, **kw):
        calls.append(url)
        raise _http_error(503 if len(calls) < 3 else 400)

    monkeypatch.setattr(requests, "get", fake_get)
    try:
        clips.fetch_feed(CHANNEL, waits=(1, 2, 3), sleep=waits.append)
    except requests.exceptions.HTTPError as e:
        assert e.response.status_code == 400            # the 400 is not retried
    assert len(calls) == 3 and waits == [1, 2]


def test_a_passing_hiccup_alerts_only_after_several_runs(database, monkeypatch, sent_alerts):
    monkeypatch.setenv("YOUTUBE_CHANNEL_ID", CHANNEL)
    monkeypatch.setattr(clips, "ALERT_AFTER", 3)

    def down(cid):
        raise _http_error(503)

    for _ in range(2):
        assert clips.safe_sync(fetch=down)["status"] == "failed"
    assert sent_alerts == []
    clips.safe_sync(fetch=down)
    assert len(sent_alerts) == 1 and "3 runs in a row" in sent_alerts[0][0]
    # A good run resets the count
    assert clips.safe_sync(fetch=lambda cid: FEED)["status"] == "ok"
    clips.safe_sync(fetch=down)
    assert len(sent_alerts) == 1


def test_a_real_error_alerts_right_away(database, monkeypatch, sent_alerts):
    monkeypatch.setenv("YOUTUBE_CHANNEL_ID", CHANNEL)
    clips.safe_sync(fetch=lambda cid: b"<not xml")
    assert len(sent_alerts) == 1 and sent_alerts[0][1] == "clips"
