import neon_usage


class Resp:
    def __init__(self, payload, status=200):
        self._p, self.status_code = payload, status

    def json(self):
        return self._p

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class Http:
    def __init__(self, project, status=200):
        self.project, self.status, self.calls = project, status, []

    def get(self, url, headers=None, timeout=None):
        self.calls.append((url, headers))
        return Resp({"project": self.project}, self.status)


def test_skipped_without_key(monkeypatch):
    monkeypatch.delenv("NEON_API_KEY", raising=False)
    sent = []
    assert neon_usage.main(http=Http({}), send=lambda *a, **k: sent.append(a)) == 0
    assert sent == []


def test_warns_by_level_and_month(monkeypatch):
    monkeypatch.setenv("NEON_API_KEY", "k")
    monkeypatch.delenv("NEON_PROJECT_ID", raising=False)
    http = Http({"data_transfer_bytes": 4_000_000_000, "compute_time_seconds": 3600 * 20,
                 "consumption_period_start": "2026-12-01T00:00:00Z"})
    sent = []
    neon_usage.main(http=http, send=lambda text, key=None: sent.append((text, key)))
    assert http.calls[0][0].endswith("/projects/lively-art-27046255")
    assert http.calls[0][1]["Authorization"] == "Bearer k"
    assert len(sent) == 1                                   # transfer 80 %, compute 20 %
    assert "4.00 of 5 GB" in sent[0][0] and sent[0][1] == "neon-transfer-75-2026-12"


def test_over_the_limit_says_suspended(monkeypatch):
    monkeypatch.setenv("NEON_API_KEY", "k")
    sent = []
    neon_usage.main(http=Http({"data_transfer_bytes": 5_530_000_000}),
                    send=lambda text, key=None: sent.append((text, key)))
    assert "suspended" in sent[0][0] and "-90-" in sent[0][1]


def test_api_error_never_fails(monkeypatch):
    monkeypatch.setenv("NEON_API_KEY", "k")
    assert neon_usage.main(http=Http({}, status=500), send=lambda *a, **k: None) == 0


def test_levels():
    assert neon_usage.level(49.9) is None
    assert neon_usage.level(50) == 50 and neon_usage.level(91) == 90
