import datetime as dt

import xbox_clips_probe as probe


def test_parse_when_handles_xbox_fractions_and_z():
    when = probe.parse_when("2026-12-02T03:12:45.1234567Z")
    assert when == dt.datetime(2026, 12, 2, 3, 12, 45, 123456, tzinfo=dt.timezone.utc)
    assert probe.parse_when("2026-12-02T03:12:45Z").tzinfo is not None
    assert probe.parse_when("") is None
    assert probe.parse_when("nope") is None


def test_capture_item_keeps_no_urls():
    raw = {"gameClipId": "abc", "dateRecorded": "2026-12-02T03:12:45Z", "titleName": "Halo Infinite",
           "durationInSeconds": 30, "gameClipUris": [{"uri": "https://example/clip.mp4"}]}
    c = probe.capture_item(raw, "clip")
    assert c["id"] == "abc" and c["title"] == "Halo Infinite" and c["seconds"] == 30
    assert c["has_download"] is True
    assert "https://" not in str(c)


def test_items_from_known_shapes():
    assert probe.items_from({"gameClips": [1]}) == [1]
    assert probe.items_from({"screenshots": [2]}) == [2]
    assert probe.items_from({"values": [3]}) == [3]
    assert probe.items_from(None) == []


def test_download_uri_shapes():
    raw = {"gameClipUris": [{"uri": "https://x/manifest", "uriType": "SmoothStreaming"},
                            {"uri": "https://x/clip.mp4", "uriType": "Download", "expiration": "E"}]}
    assert probe.download_uri(raw) == ("https://x/clip.mp4", "E")
    raw = {"contentLocators": [{"locatorType": "Thumbnail_Small", "uri": "t"},
                               {"locatorType": "Download", "uri": "d", "expiration": "E2"}]}
    assert probe.download_uri(raw) == ("d", "E2")
    assert probe.download_uri({}) == (None, None)


def test_download_uri_numeric_type():
    raw = {"gameClipUris": [{"uri": "https://x/abc/manifest", "uriType": 3},
                            {"uri": "https://x/abc/GameClip.MP4?sig=1", "uriType": 2, "expiration": "E"}]}
    assert probe.download_uri(raw) == ("https://x/abc/GameClip.MP4?sig=1", "E")
    assert probe.download_uri({"gameClipUris": [{"uri": "https://x/file", "uriType": 1}]})[0] == "https://x/file"
