"""Ticker extraction from social/news text.

The hard part is precision: Reddit is full of ALL-CAPS words that look like
tickers ("YOLO", "CEO", "USA", "DD", "IMO"). We accept a token as a ticker if:
  * it is written as a cashtag ($AAPL)  -> always accepted, OR
  * it is in our known-ticker universe AND not in the slang/English blocklist.

The known universe is seeded with a curated liquid set and can be extended at
runtime by validate_online() (yfinance) or by loading a universe file.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from ..config import DATA_DIR

# --- Curated known-ticker universe (liquid names + popular meme/penny) --------
_SEED_TICKERS = """
AAPL MSFT GOOGL GOOG AMZN META NVDA TSLA AVGO ORCL CRM ADBE AMD INTC QCOM TXN
MU CSCO IBM NOW SHOP UBER LYFT ABNB SNOW PLTR NET DDOG CRWD ZS PANW FTNT MDB
SNAP PINS RBLX U COIN HOOD SOFI AFRM UPST SQ PYPL V MA AXP JPM BAC WFC GS MS
C SCHW BLK BRK.B BRK.A KO PEP MCD SBUX CMG NKE LULU DIS NFLX WBD PARA CMCSA T
VZ TMUS XOM CVX COP SLB OXY PSX MPC VLO ENPH FSLR PLUG RUN SEDG BE CVNA CVS
UNH CI HUM ELV MRK PFE JNJ ABBV LLY BMY GILD AMGN BIIB MRNA REGN VRTX TMO DHR
ISRG MDT SYK BSX ZBH BA LMT RTX NOC GD HON GE CAT DE MMM EMR ETN PH ITW CMI
F GM RIVN LCID FSR NKLA WKHS RIDE GOEV HYLN CHPT BLNK EVGO QS
WMT TGT COST HD LOW DG DLTR KR TJX ROST BBY M KSS JWN GPS BBBYQ
GME AMC BB NOK KOSS EXPR NAKD SNDL TLRY CGC ACB CRON HEXO OGI
SPCE DKNG PENN MGM WYNN LVS CZR BYD
MARA RIOT CLSK HUT BITF WULF CIFR BTBT CAN EBON SOS
NVAX OCGN INO SRNE BNGO CTXR ATOS PROG BBIG MULN GNS HKD AMTD
FUBO CLOV WISH ROOT SKLZ OPEN Z ZG RDFN COMP
PLTR SOFI LCID CHPT DWAC PHUN BENE MARK CENN INDO IMPP HLBZ RELI COSM
BABA JD PDD NIO XPEV LI BIDU TCEHY NTES TME BILI IQ DIDI
TSM ASML SAP SONY TM NSANY HMC
SPY QQQ IWM DIA VTI VOO ARKK ARKG TQQQ SQQQ SOXL SOXS UVXY VXX SPXL SPXU
XLF XLE XLK XLV XLU XLI XLP XLY XLB XLC XLRE GLD SLV USO UNG TLT HYG GDX GDXJ
UPRO LABU LABD YINN FNGU BOIL KOLD JNUG NUGT DUST
COIN MSTR HOOD RIOT MARA
SMCI ARM DELL HPQ HPE WDC STX NTAP ANET JNPR
CELH MNST KDP STZ TAP BUD DEO
PARA WBD ROKU FUBO SPOT WMG
DAL UAL AAL LUV JBLU SAVE ALK   CCL RCL NCLH
ABT BAX BDX EW HOLX IDXX IQV LH DGX A ALGN
DPST TZA TNA FAS FAZ ERX ERY
AI PATH BBAI SOUN GFAI VRT SMR OKLO CEG VST TLN NNE LEU UEC CCJ DNN NXE UUUU
IONQ RGTI QBTS QUBT ARQQ LAES
""".split()

_SEED_SET = {t.strip().upper() for t in _SEED_TICKERS if t.strip()}

# --- Blocklist: things that LOOK like tickers but aren't (WSB slang, English) -
BLOCKLIST = {
    # WSB / trading slang
    "YOLO", "DD", "FD", "CEO", "CFO", "IPO", "ATH", "ATL", "EOD", "EOW", "AH",
    "PM", "ER", "EPS", "PE", "PT", "TA", "FA", "IV", "OI", "ITM", "OTM", "ATM",
    "HODL", "FOMO", "FUD", "WSB", "GG", "RIP", "LOL", "LMAO", "IMO", "IMHO",
    "TLDR", "EDIT", "TA", "USD", "USA", "US", "UK", "EU", "CEO", "SEC", "FED",
    "IRS", "GDP", "CPI", "PPI", "FOMC", "QE", "ETF", "ETN", "IRA", "HSA", "401K",
    "AKA", "FYI", "ASAP", "DIY", "FAQ", "NSFW", "TIL", "AMA", "IANAL", "NGL",
    "GAIN", "LOSS", "PUMP", "DUMP", "MOON", "BEAR", "BULL", "CALL", "PUT",
    "BUY", "SELL", "HOLD", "LONG", "SHORT", "GO", "UP", "DOWN", "RED", "GREEN",
    # common English words that are also tickers we don't want auto-matched
    "A", "I", "AM", "PM", "BE", "SO", "OR", "IT", "ALL", "ANY", "ARE", "FOR",
    "NOW", "ONE", "OUT", "SEE", "TWO", "WHO", "BIG", "NEW", "OLD", "CAN", "HAS",
    "HAD", "GET", "GOT", "HOW", "WHY", "YES", "NO", "OK", "OKAY", "REALLY",
    "EV", "AI", "OG", "VS", "PER", "APE", "APES", "TITS", "JACKED",
    # Note: some of these ARE real tickers (A, F, GO, AI, EV...). Cashtags ($A,
    # $F) still work; we just don't auto-match the bare word to avoid noise.
}

CASHTAG_RE = re.compile(r"\$([A-Za-z]{1,5}(?:\.[A-Za-z])?)\b")
BAREWORD_RE = re.compile(r"\b([A-Z]{1,5}(?:\.[A-Z])?)\b")

_universe_file = DATA_DIR / "ticker_universe.txt"


@lru_cache(maxsize=1)
def known_tickers() -> frozenset[str]:
    """Seed set plus any downloaded universe file."""
    universe = set(_SEED_SET)
    if _universe_file.exists():
        for line in _universe_file.read_text().splitlines():
            t = line.strip().upper()
            if t:
                universe.add(t)
    return frozenset(universe)


def is_known(ticker: str) -> bool:
    return ticker.upper() in known_tickers()


def extract_tickers(text: str, extra_valid: set[str] | None = None) -> list[str]:
    """Return the list of ticker symbols mentioned (with repeats preserved so
    callers can count mentions per document)."""
    if not text:
        return []
    valid = known_tickers()
    if extra_valid:
        valid = valid | {t.upper() for t in extra_valid}
    found: list[str] = []

    # 1) Cashtags are unambiguous — always accept, even if not in our universe.
    for m in CASHTAG_RE.finditer(text):
        sym = m.group(1).upper()
        if sym not in BLOCKLIST:
            found.append(sym)

    # 2) Bare uppercase words: accept only if a known ticker and not slang.
    for m in BAREWORD_RE.finditer(text):
        sym = m.group(1).upper()
        if sym in BLOCKLIST:
            continue
        if sym in valid:
            found.append(sym)
    return found


def save_universe(tickers: set[str]) -> None:
    """Persist a downloaded ticker universe so future runs recognise more names."""
    existing = set()
    if _universe_file.exists():
        existing = {l.strip().upper() for l in _universe_file.read_text().splitlines() if l.strip()}
    existing |= {t.upper() for t in tickers}
    _universe_file.write_text("\n".join(sorted(existing)))
    known_tickers.cache_clear()
