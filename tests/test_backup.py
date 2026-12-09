import datetime as dt
import shutil

import pytest

import backup


def test_direct_url_drops_pooler():
    url = "postgresql://u:p@ep-empty-tree-ardn8whm-pooler.c-4.us-west-2.aws.neon.tech/neondb?sslmode=require"
    assert backup.direct_url(url) == \
        "postgresql://u:p@ep-empty-tree-ardn8whm.c-4.us-west-2.aws.neon.tech/neondb?sslmode=require"
    assert backup.direct_url("postgresql://localhost/x") == "postgresql://localhost/x"


def test_slots_rotate_monthly():
    keys = [backup.slot_key(dt.date(2026, m, 1)) for m in range(1, 13)]
    assert set(keys) == {f"slot-{i}.dump" for i in range(4)}
    assert keys[0] != keys[1] != keys[2] != keys[3] and keys[0] == keys[4]


def test_dump_stores_latest_slot_and_info(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u@ep-x-pooler.neon.tech/db")
    calls, stored = [], {}

    def fake_run(cmd, check):
        calls.append(cmd)
        open(cmd[cmd.index("--file") + 1], "wb").write(b"DUMP")
    backup.dump(run=fake_run, put=lambda k, d, *a: stored.__setitem__(k, d),
                today=dt.date(2026, 12, 1))
    assert calls[0][0] == "pg_dump" and calls[0][-1] == "postgresql://u@ep-x.neon.tech/db"
    assert stored["latest.dump"] == b"DUMP" and stored["slot-0.dump"] == b"DUMP"
    assert b'"bytes": 4' in stored["latest.json"]


def test_restore_missing_backup(monkeypatch):
    monkeypatch.setenv("RESTORE_DATABASE_URL", "postgresql://localhost/x")
    with pytest.raises(SystemExit):
        backup.restore("slot-9.dump", get=lambda k: None)


@pytest.mark.skipif(not shutil.which("pg_dump"), reason="pg_dump not installed")
def test_round_trip(database, monkeypatch):
    """A real dump of the test database restored into itself (pg_restore --clean)."""
    import conftest
    import re
    import subprocess
    import psycopg
    client = int(re.search(r"(\d+)", subprocess.run(["pg_dump", "--version"], capture_output=True,
                                                      text=True).stdout).group(1))
    with psycopg.connect(conftest.TEST_DATABASE_URL) as conn:
        server = int(conn.execute("SHOW server_version_num").fetchone()[0]) // 10000
    if client != server:     # a newer pg_dump writes settings an older server rejects
        pytest.skip(f"pg_dump {client} vs server {server}")
    database.sync_players({"2533274800000001": "Someone"})
    monkeypatch.setenv("DATABASE_URL", conftest.TEST_DATABASE_URL)
    monkeypatch.setenv("RESTORE_DATABASE_URL", conftest.TEST_DATABASE_URL)
    stored = {}
    backup.dump(put=lambda k, d, *a: stored.__setitem__(k, d))
    database.close()
    backup.restore(get=lambda k: (stored[k], "application/octet-stream"))
    import psycopg
    with psycopg.connect(conftest.TEST_DATABASE_URL) as conn:
        assert conn.execute("SELECT gamertag FROM players").fetchall() == [("Someone",)]
