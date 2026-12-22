"""Demo-mode linked accounts: a realistic sample Fidelity "Positions" download.

Built as CSV text and fed through the real parser, so demo mode exercises the
same import path as a real account. Prices match the demo quotes. Every account
is stored with demo=1 and engine.brokerage wipes them (and the Portfolio rows
they created) the first time the app runs live.
"""
from __future__ import annotations

from ..engine import brokerage as bk
from .sample_data import SAMPLE_QUOTES

_EXTRA = {"VTI": (318.40, 0.5), "VXUS": (71.30, 0.2), "VOO": (601.20, 0.4), "SCHD": (28.40, 0.3)}

# (account no, account name, symbol, description, shares, avg cost)
_ROWS = [
    ("Z90000417", "Individual", "SPAXX**", "HELD IN MONEY MARKET", None, None, 1842.55),
    ("Z90000417", "Individual", "NVDA", "NVIDIA CORPORATION", 22.0, 118.40, None),
    ("Z90000417", "Individual", "AAPL", "APPLE INC", 15.0, 191.25, None),
    ("Z90000417", "Individual", "PLTR", "PALANTIR TECHNOLOGIES INC CL A", 60.0, 41.10, None),
    ("Z90000417", "Individual", "AMD", "ADVANCED MICRO DEVICES INC", 12.0, 182.60, None),
    ("Z90000417", "Individual", "SOFI", "SOFI TECHNOLOGIES INC", 150.0, 9.85, None),
    ("Z90000417", "Individual", "TSLA", "TESLA INC", 4.0, 362.00, None),
    ("Z90000417", "Individual", "Pending Activity", "", None, None, -120.00),
    ("239000552", "ROTH IRA", "FZFXX**", "FIDELITY TREASURY ONLY MONEY MARKET FUND", None, None, 418.20),
    ("239000552", "ROTH IRA", "VTI", "VANGUARD TOTAL STOCK MARKET ETF", 21.5, 262.10, None),
    ("239000552", "ROTH IRA", "VXUS", "VANGUARD TOTAL INTL STOCK ETF", 48.0, 60.35, None),
    ("239000552", "ROTH IRA", "MSFT", "MICROSOFT CORP", 3.0, 410.00, None),
    ("X61000893", "Health Savings Account", "FDRXX**", "FIDELITY GOVERNMENT CASH RESERVES", None, None, 650.00),
    ("X61000893", "Health Savings Account", "VOO", "VANGUARD S&P 500 ETF", 2.4, 520.75, None),
    ("X61000893", "Health Savings Account", "KO", "COCA-COLA CO", 10.0, 63.40, None),
]

_HDR = ("Account Number,Account Name,Symbol,Description,Quantity,Last Price,Last Price Change,Current Value,"
        "Today's Gain/Loss Dollar,Today's Gain/Loss Percent,Total Gain/Loss Dollar,Total Gain/Loss Percent,"
        "Percent Of Account,Cost Basis Total,Average Cost Basis,Type")


def _m(v: float, sign: bool = False) -> str:
    s = f"${abs(v):,.2f}"
    s = ("-" if v < 0 else ("+" if sign else "")) + s
    return f'"{s}"' if "," in s else s


def _quote(tk: str) -> tuple[float, float]:
    q = SAMPLE_QUOTES.get(tk)
    if q:
        return float(q["price"]), float(q.get("day_change_pct") or 0)
    return _EXTRA[tk]


def demo_csv() -> str:
    lines = [_HDR]
    for acct, name, sym, desc, sh, avg, cash in _ROWS:
        if sh is None:
            lines.append(f"{acct},{name},{sym},{desc},,,,{_m(cash)},,,,,,,,Cash,")
            continue
        px, dcp = _quote(sym)
        val = px * sh
        prev = px / (1 + dcp / 100)
        day = (px - prev) * sh
        cost = avg * sh
        gain = val - cost
        lines.append(",".join([acct, name, sym, desc, f"{sh:g}", _m(px), _m(px - prev, True), _m(val),
                               _m(day, True), f"{dcp:+.2f}%", _m(gain, True), f"{gain / cost * 100:+.2f}%", "",
                               _m(cost), _m(avg), "Cash", ""]))
    lines += ["", '"The data and information in this spreadsheet is provided to you solely for your use and is '
              'not for distribution. (StockFinder demo sample — not a real account.)"', "",
              '"Date downloaded Dec-17-2026 4:05 p.m ET"']
    return "\n".join(lines) + "\n"


def seed_if_empty() -> bool:
    """Seed the sample Fidelity import once per demo session (demo mode only)."""
    if not bk._demo_mode():
        return False
    bk.init_tables()
    from .. import db
    with db.get_conn() as conn:
        if conn.execute("SELECT 1 FROM broker_accounts LIMIT 1").fetchone():
            return False
    if db.kv_get(bk.DEMO_DISMISSED_KEY):
        return False                      # user cleared the demo account, so leave it cleared
    bk.import_csv(demo_csv(), demo=True)
    return True
