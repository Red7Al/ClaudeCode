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


@pytest.mark.xfail(strict=True, reason="P-180 gap: a real outage with no IONOS file makes _stored_doc return None, so api_thread answers 200 [] and caches it; the 503 path is only reached if _stored_doc itself raises")
def test_db_down_and_no_file_is_503_and_not_cached(down):
    r = server.app.test_client().get("/api/thread/ABC")
    assert r.status_code == 503, (r.status_code, r.get_json())
    assert "thread:ABC" not in server._PNG_CACHE


def test_db_down_serves_the_ionos_file(down):
    (down / "thread_by_ticker.json").write_text(json.dumps({"records": {"ABC": ["lead"]}}), encoding="utf-8")
    r = server.app.test_client().get("/api/thread/ABC")
    assert r.status_code == 200 and r.get_json()["parts"] == ["lead"]
