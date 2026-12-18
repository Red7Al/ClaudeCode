"""Specialist (P-180): the DB really fails (the web_store calls raise), with and without an IONOS file.
Through the real _stored_doc, not a stub of it. An unreadable store must not be answered 200/[] and cached."""
import json
import pytest
import hvf_web.server as server


@pytest.fixture()
def down(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise RuntimeError("db down postgres://user:pw@host")
    monkeypatch.setattr("web_store.read_json_store_revision", boom, raising=False)
    monkeypatch.setattr("web_store.load_json_store", boom, raising=False)
    monkeypatch.setattr(server, "_PRECOMPUTED_DIR", str(tmp_path))
    for d in (server._REVISION_CACHE, server._STORED_DOC_CACHE, server._PRECOMPUTED_CACHE, server._PNG_CACHE):
        d.clear()
    yield tmp_path
    for d in (server._REVISION_CACHE, server._STORED_DOC_CACHE, server._PRECOMPUTED_CACHE, server._PNG_CACHE):
        d.clear()


def test_db_down_and_no_file_is_503_and_not_cached(down):
    r = server.app.test_client().get("/api/thread/ABC")
    assert r.status_code == 503, (r.status_code, r.get_json())
    assert "thread:ABC" not in server._PNG_CACHE


def test_db_down_serves_the_ionos_file(down):
    (down / "thread_by_ticker.json").write_text(json.dumps({"records": {"ABC": ["lead"]}}), encoding="utf-8")
    r = server.app.test_client().get("/api/thread/ABC")
    assert r.status_code == 200 and r.get_json()["parts"] == ["lead"]


def test_second_request_within_ttl_is_503_and_probes_once(down, monkeypatch):
    calls = []
    def boom(*a, **k):
        calls.append(a)
        raise RuntimeError("db down")
    monkeypatch.setattr("web_store.read_json_store_revision", boom, raising=False)
    c = server.app.test_client()
    assert c.get("/api/thread/ABC").status_code == 503
    assert c.get("/api/thread/ABC").status_code == 503
    assert len(calls) == 1
    assert "thread:ABC" not in server._PNG_CACHE


def test_held_copy_without_file_is_served(down):
    server._STORED_DOC_CACHE["thread_by_ticker"] = ("rev1", {"records": {"ABC": ["held"]}})
    r = server.app.test_client().get("/api/thread/ABC")
    assert r.status_code == 200 and r.get_json()["parts"] == ["held"]


def test_panel_and_cards_callers_degrade_during_outage(down):
    assert server._panel_records("thread_by_ticker") == {}
    assert server._best_cards_stored() is None
