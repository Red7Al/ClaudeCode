"""Test specialist 2026-12-01: get_jobs -- the call every hourly Cron Watch run makes first -- over the REAL JOBS registry
(setup_cronjobs.py, read by AST, no GitHub token so no network). On 24d23c3 it raised ValueError on "45 0 * * 0,2-6"
(Cron Watch runs 46642696342 and 46652697679 failed). Every registered job must come back with a readable frequency."""
import pytest


@pytest.fixture
def sj(monkeypatch):
    from hvf_web import scheduled_jobs as sj
    monkeypatch.setattr(sj, "_gh_token", lambda: None)
    monkeypatch.setitem(sj._cache, "ts", 0.0)
    monkeypatch.setitem(sj._cache, "data", None)
    return sj


def test_get_jobs_returns_every_registered_job(sj):
    registry = sj._load_jobs()
    data = sj.get_jobs(force=True)
    assert data.get("error", "").startswith("no GitHub token")      # definitions only: nothing fetched
    got = {j["raw_title"]: j["frequency"] for j in data["jobs"]}
    assert set(got) == {t for t, _, _ in registry}
    assert got["IG Listing Evidence"] == "00:45 UTC, Sun & Tue-Sat"


@pytest.mark.parametrize("cron", ["45 0 * * 0,2-6", "0 1 * * 1-5/2", "0 1 * * mon-fri", "0 1 * * ,", "0 1 * * 1,,3",
                                  "0 1 * * 7", "bad", "", "0 1 * * 1-", "*/5 0-6 * * 1-5"])
def test_cron_human_never_raises(sj, cron):
    assert isinstance(sj._cron_human(cron), str)
