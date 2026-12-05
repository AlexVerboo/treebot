"""openxbl_probe.py: summary of an OpenXBL clips answer (no network)."""

import openxbl_probe as probe


def test_clip_list_finds_the_list_under_any_key():
    assert probe.clip_list({"values": [1, 2]}) == [1, 2]
    assert probe.clip_list({"data": {"gameClips": [3]}}) == [3]
    assert probe.clip_list([4]) == [4]
    assert probe.clip_list({"other": 1}) == []


def test_summarize_counts_games_and_halo_infinite():
    items = [
        {"titleName": "Halo Infinite", "titleId": 2043073184, "dateRecorded": "2026-12-01T03:00:00Z"},
        {"titleName": "Halo Infinite", "titleId": 2043073184, "dateRecorded": "2026-12-03T03:00:00Z"},
        {"titleName": "HELLDIVERS 2", "dateRecorded": "2026-11-06T03:00:00Z"},
    ]
    lines = probe.summarize(items)
    assert lines[0] == "   2  Halo Infinite  (newest 2026-12-03)"
    assert lines[1] == "   1  HELLDIVERS 2  (newest 2026-11-06)"
    assert lines[-1] == "Halo Infinite items: 2"


def test_missing_key_fails(monkeypatch, capsys):
    monkeypatch.delenv("OPENXBL_API_KEY", raising=False)
    assert probe.main() == 1
    assert "OPENXBL_API_KEY" in capsys.readouterr().out
