"""The local API must refuse other websites (CSRF) and foreign Host headers (DNS rebinding)."""
from fastapi.testclient import TestClient

from stockfinder import server


def _c():
    return TestClient(server.app)


def test_foreign_host_is_refused():
    r = _c().get("/api/health", headers={"host": "attacker.example"})
    assert r.status_code == 403


def test_loopback_hosts_are_fine():
    for h in ("127.0.0.1:8765", "localhost:8765", "[::1]:8765"):
        assert _c().get("/api/health", headers={"host": h}).status_code == 200


def test_cross_origin_post_is_refused():
    r = _c().post("/api/settings", headers={"host": "127.0.0.1:8765", "origin": "https://evil.example",
                                            "content-type": "text/plain"}, content='{"notify":{}}')
    assert r.status_code == 403


def test_null_origin_and_cross_site_fetch_are_refused():
    c = _c()
    assert c.post("/api/settings", headers={"host": "127.0.0.1:8765", "origin": "null"}, json={}).status_code == 403
    assert c.get("/api/brokerage", headers={"host": "127.0.0.1:8765", "sec-fetch-site": "cross-site"}).status_code == 403


def test_same_origin_request_passes_the_guard():
    r = _c().get("/api/health", headers={"host": "127.0.0.1:8765", "origin": "http://127.0.0.1:8765",
                                         "sec-fetch-site": "same-origin"})
    assert r.status_code == 200
