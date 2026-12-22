"""Offline checks for provider selection and network availability."""
from types import SimpleNamespace

import requests

from stockfinder import connectivity
from stockfinder.engine import analyst


def test_reddit_timeout_and_blocked_sources(monkeypatch):
    def partial(url, **kwargs):
        if 'reddit' in url:
            raise requests.Timeout()
        return SimpleNamespace(status_code=200 if 'yahoo' in url else 403)
    monkeypatch.setattr(requests, 'get', partial)
    assert connectivity.network_ok()
    monkeypatch.setattr(requests, 'get', lambda *a, **kw: SimpleNamespace(status_code=429))
    assert not connectivity.network_ok()


def test_local_desk_stays_on_loopback(monkeypatch):
    monkeypatch.setitem(analyst.CONFIG, "desk_local_model", "test-model")
    monkeypatch.setitem(analyst.CONFIG, "desk_local_port", 12121)
    sent = []
    def send(session, url, **kw):
        sent.append((session.trust_env, url, kw))
        return SimpleNamespace(status_code=200, json=lambda: {"choices": [{"message": {"content": "Answer"}}]})
    monkeypatch.setattr(requests.Session, "post", send)
    assert analyst.status()["local"]
    assert analyst.call_local([{"role": "user", "content": "Test"}])["text"] == "Answer"
    trust, url, options = sent[0]
    assert trust is False and url == "http://127.0.0.1:12121/v1/chat/completions"
    assert options["allow_redirects"] is False and "headers" not in options
    assert options["json"]["messages"][0]["content"] == analyst.SYSTEM_PROMPT
    monkeypatch.setitem(analyst.CONFIG, "desk_local_port", "1@example.com")
    assert not analyst.call_local([])["ok"]
    assert len(sent) == 1


def test_local_failure_never_falls_back_to_cloud(monkeypatch):
    monkeypatch.setitem(analyst.CONFIG, "desk_local_model", "offline")
    monkeypatch.setattr(analyst, "prepare", lambda *args: {"thread": {"id": 1}, "messages": [], "user": {"id": 2}})
    monkeypatch.setattr(analyst, "drop_message", lambda mid: None)
    def offline(*args, **kw):
        raise requests.Timeout("private")
    monkeypatch.setattr(requests.Session, "post", offline)
    def cloud(*args):
        raise AssertionError("Unexpected cloud fallback")
    answer = analyst.ask("test", claude_fn=cloud)
    assert not answer["ok"] and "private" not in answer["error"]
