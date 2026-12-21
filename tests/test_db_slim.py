"""Old signal rows lose their display-only fields; history fields survive."""
import json
from datetime import datetime, timedelta, timezone

from stockfinder import db


def _row(tk):
    return {"ticker": tk, "score": 70, "rating": "Buy", "price": 10.0, "mentions": 5,
            "components": {"mention_volume": 0.4}, "ape_mentions": 3,
            "news": [{"title": "h"}], "sample_posts": [{"title": "p"}], "spark": [1, 2, 3]}


def test_slim_old_signals_keeps_history_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init_db()
    db.save_scan("full", {}, [_row("OLD")])
    db.save_scan("full", {}, [_row("NEW")])
    old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    with db.get_conn() as c:
        c.execute("UPDATE signals SET ran_at=? WHERE ticker='OLD'", (old,))

    assert db.slim_old_signals() == 1
    assert db.slim_old_signals() == 0          # idempotent

    with db.get_conn() as c:
        got = {r["ticker"]: json.loads(r["detail"]) for r in c.execute("SELECT ticker, detail FROM signals")}
    for k in db.SLIM_KEYS:
        assert k not in got["OLD"]
        assert k in got["NEW"]
    assert got["OLD"]["components"] == {"mention_volume": 0.4}
    assert got["OLD"]["ape_mentions"] == 3
