"""Read-only comparison of rankings recorded at scan time."""
from fastapi import APIRouter, HTTPException

from . import db
from .engine import models, report_card
from .sources.http import TTLCache

router = APIRouter()
_compared = TTLCache(600)


@router.get("/api/models")
def api_models():
    # keyed by scan, so a new one shows up at once; prices refresh every ten minutes
    with db.get_conn() as conn:
        last = conn.execute("SELECT MAX(id) FROM scans").fetchone()[0]
    mode = "demo" if report_card._demo_mode() else "live"
    key = f"{mode}:{last}"
    hit = _compared.get(key)
    if hit is None:
        hit = models.compare()
        rows = hit.get("results") or []
        if any(r["n"] for r in rows) or not any(r["eligible"] for r in rows):    # else prices didn't load: ask again
            _compared.clear()
            _compared.put(key, hit)
    return hit


@router.get("/api/models/replay/{scan_id}")
def api_replay(scan_id: int):
    result = models.replay(scan_id)
    if result is None:
        raise HTTPException(status_code=404, detail="No eligible live ranking for this scan.")
    return result
