<div align="center">

<img src="stockfinder/web/icons/icon-192.png" width="88" alt="StockFinder icon">

# StockFinder

**A self-hosted stock research desk — signal scanner, linked brokerage accounts, quality and risk checks, a strategy report card, an AI analyst, decision journal and long-term investing tracker — that runs as a full-screen desktop app you can pin to your taskbar.**

[![tests](https://github.com/CarsonHill27/stockfinder/actions/workflows/tests.yml/badge.svg)](https://github.com/CarsonHill27/stockfinder/actions/workflows/tests.yml)
![version](https://img.shields.io/badge/version-3.1.0-FFB338)
![python](https://img.shields.io/badge/python-3.10–3.14-3776ab)
![platform](https://img.shields.io/badge/platform-Windows%20·%20macOS%20·%20Linux-555)
![status](https://img.shields.io/badge/status-work%20in%20progress-orange)

<img src="docs/screenshots/dashboard.png" alt="StockFinder dashboard" width="100%">

</div>

StockFinder reads Reddit, StockTwits, X, TikTok, YouTube, news, SEC filings, congress trades and options flow, and scores every ticker it finds. Then it tries hard to keep you honest: a **quality layer** stops buzz alone from making a "Buy", a **strategy report card** refuses to call the signals ready for real money until the statistics say so, **risk tools** size every position, and a **decision journal** grades your process separately from your luck. A **long-term tab** handles the boring core of a portfolio: target mix, paycheck contributions, rebalancing and tax lots. Everything runs locally: the server only listens on `127.0.0.1`, and your API keys never leave your machine.

> [!CAUTION]
> **Work in progress.** StockFinder is a personal project under active development. Its signals and scores have **not been tested with real money or real investing** yet. The strategy report card exists precisely to find out whether they hold up. Expect bugs, rough edges and breaking changes.

> [!WARNING]
> **Not financial advice.** StockFinder turns crowd chatter, filings and price action into signals so *your own* research goes faster. Sentiment can be gamed by pump campaigns, congress trades are disclosed weeks late, and options flow is often just hedging.

## Highlights

| | |
|---|---|
| 🔁 **Pipeline & Today** | Every idea on one board from Spotted to Reviewed with a single next step, a trade inbox that links broker-synced buys and sells back to your plans, and a Today list of what actually needs you |
| 🔗 **Linked accounts** | Read-only Fidelity (and other broker) sync through SnapTrade Personal, or drop Fidelity's positions CSV — every account, position and cost basis flows into Portfolio, risk and alerts. Never places orders |
| 🗺️ **Market map & Compare** | A full-screen sector / holdings / signals treemap, normalized multi-ticker charts with volatility, drawdown and a correlation grid, and Buy-list streaks |
| 💬 **Ask the desk** | An AI analyst (your Anthropic key) that sees your scans, holdings, watchlist and journal, always gives the bear case, and teaches the terms it uses |
| 🏆 **Quests** | MMO-style achievements that only reward good habits — sizing, journaling, diversifying, reviewing — never trading volume or returns |
| 📡 **Multi-source signals** | Reddit, ApeWisdom, StockTwits, 23 news feeds, plus X / TikTok / YouTube / congress / Finviz insider buys via Apify |
| 🧮 **0–100 Signal Score** | Six components (volume, velocity, social & news sentiment, momentum, smart money), self-tuning from forward returns |
| 🏦 **Smart money** | SEC Form 4 insider buys, congress trades, unusual options activity, analyst stance |
| ✅ **Ready for real money?** | Strategy report card that grades the **signal track record** — every past Buy / Strong Buy call as a hypothetical equal-weight buy held 10 trading days vs SPY, after costs — with win rate, expectancy, an equity curve, bootstrap confidence ranges, walk-forward checks and a strict readiness gate |
| 🏢 **Quality layer** | A separate 0–100 Investor score from profitability, growth, balance sheet, valuation and cash flow; buzz-only names get their rating capped |
| 🛡️ **Risk tools** | 1%-rule position sizing with ATR-based stops, position and sector exposure limits, and a pre-trade check |
| 📓 **Decision journal** | Trade plans with a pre-trade checklist, an AI devil's advocate ("Ask the bear"), and process-vs-outcome grading |
| 🌱 **Long-term investing** | Lot-level tracking across 401(k) / IRA / taxable, target allocation and rebalancing, a paycheck investing planner, holding periods and wash-sale warnings |
| 🩺 **Data health** | Per-source health for every scan, a scan trust score, and concrete fix hints when a feed is blocked or capped |
| 🌙 **23/5 market aware** | Overnight, pre-market and after-hours sessions, NYSE holidays, and gap-at-open alerts |
| 📊 **Proves itself** | Performance tracking, per-source backtests ("does TikTok actually predict anything?") and weight tuning |
| 🔔 **Alerts anywhere** | Take-profit, stop-loss, trailing stop, sentiment flips, watchlist targets, sector rotation, gaps. Sent to Windows, Discord or your phone (ntfy) |
| 📚 **Learning hub** | 140+ plain-language terms, guides and flashcards; hover any dotted label in the app to learn what it means |
| ⚡ **Fast** | Stale-while-revalidate caching, prefetching and gzip, so tab switches take ~30 ms |

## Screenshots

| Linked accounts | Market map |
|---|---|
| <img src="docs/screenshots/accounts.png" alt="Accounts page with linked Fidelity accounts"> | <img src="docs/screenshots/market-map.png" alt="Market map treemap"> |
| **Signals** | **Ticker drawer** |
| <img src="docs/screenshots/signals.png" alt="Signals table with loot-tier ratings"> | <img src="docs/screenshots/ticker-drawer.png" alt="Ticker drawer"> |
| **Compare** | **Ask the desk** |
| <img src="docs/screenshots/compare.png" alt="Compare tickers"> | <img src="docs/screenshots/ask-the-desk.png" alt="AI analyst chat"> |
| **Strategy report card** | **Quests** |
| <img src="docs/screenshots/report-card.png" alt="Strategy report card"> | <img src="docs/screenshots/quests.png" alt="Habit quests"> |
| **Decision journal** | **Long-term investing** |
| <img src="docs/screenshots/journal.png" alt="Decision journal"> | <img src="docs/screenshots/long-term.png" alt="Long-term investing"> |

<sub>Screenshots use the built-in demo data.</sub>

## Quick start (Windows)

1. **Build the app once:** double-click **`build_exe.bat`**. The first build takes a couple of minutes and drops **`StockFinder.exe`** in the folder.
2. **Launch** `StockFinder.exe`. It opens in its own window, adds a tray icon and a Start-menu entry.
3. **Pin it:** right-click the taskbar icon → **Pin to taskbar**.
4. Open **Settings** and paste your **Apify token** (optional). That turns on X, TikTok, YouTube, congress trades and Finviz insider buys.
5. Hit **Scan** (or press `S`).

Closing the window hides it to the tray, so auto-scans and alerts keep running. Right-click the tray icon → **Quit** to exit.

<details>
<summary><b>Running from source / macOS / Linux</b></summary>

```bash
pip install -r requirements.txt            # core
pip install -r requirements-desktop.txt    # native window + tray (optional)
python launcher.py                          # desktop app
python launcher.py --browser                # open in your browser instead
python -m stockfinder.cli scan --depth deep # scan in the terminal
```

On Windows, `start.bat` runs from source with a console that shows errors; `run.sh` is the macOS/Linux equivalent. Builds and the Python environment live in `%LOCALAPPDATA%\StockFinder`, outside OneDrive, because OneDrive locks files mid-sync and breaks PyInstaller.
</details>

## Configuration

Settings live in **`config.yaml`** next to the app. It's created on first run and edited from the Settings page, and it **is never committed** (see `.gitignore`). `config.example.yaml` documents every option.

| Key / service | Needed? | Unlocks |
|---|---|---|
| — | no | Reddit, ApeWisdom, StockTwits, news, Yahoo fundamentals & options, SEC EDGAR, Fear & Greed, Nasdaq earnings, CoinGecko |
| Apify token | optional | X, TikTok, YouTube, congress trades, Finviz insider buys, Reddit fallback |
| Finnhub | optional (free) | better earnings calendar |
| Anthropic API key | optional | **Explain this**: a bull / bear / what-to-check brief per ticker |
| Fidelity positions CSV | no key | **Accounts** page: drop Fidelity's Positions download to see every account and mirror it into Portfolio |
| SnapTrade Personal API key | optional (free for personal use) | automatic, read-only Fidelity (and other broker) sync every 15 min during market hours |
| Alpaca | optional (free) | read-only position sync (sandbox switch is for testing only) |
| Discord webhook / ntfy topic | optional | push alerts to a channel or your phone |

<details>
<summary><b>Keeping Apify cheap</b></summary>

Each Apify source is a **job** (Settings → Apify) with an Actor, an input, a refresh interval and a max item count. Results are cached, so a 30-minute auto-scan doesn't re-buy the same tweets.

* **Quick** scans never call Apify (cache only)
* **Standard** refreshes due jobs in the background, and the next scan uses the fresh data
* **Deep / Max** wait for due jobs to finish

`max_items` caps results per run and **Max $ per run** is a hard spend cap that Apify enforces. Inputs support placeholders: `{cashtags}`, `{tickers}`, `{cashtag_query}`, `{today}`, `{days_ago_7}`, `{days_ago_30}`.
</details>

## How the score works

Every ticker gets a 0–100 **Signal Score**:

| Component | Measures |
|---|---|
| Mention volume | how much chatter, across every platform (log-scaled) |
| Mention velocity | chatter now vs the last scan (or ApeWisdom's 24h-ago count) |
| Social sentiment | VADER + a WSB slang lexicon, with StockTwits bull/bear labels |
| News sentiment | tone of real headlines |
| Price momentum | 5-day / 1-month / 3-month returns |
| Smart money | insider buys, congress buys, unusual call flow, analyst stance |

Ratings: **Strong Buy** ≥ 75 · **Buy** ≥ 60 · **Watch** ≥ 45 · **Neutral** ≥ 30 · **Avoid**.
High-risk meme names are split into a separate, guardrailed **Degen** section with risk tiers and position-size warnings.

The **Performance** tab measures how past calls actually did; the tuner suggests new weights with an out-of-sample check, and source backtests show which feeds carry real edge.

## Project layout

```
launcher.py              desktop shell: single instance, server, tray, native window
stockfinder/
  scan.py                scan orchestrator
  server.py              FastAPI app (+ routes_<feature>.py for movers, report,
                         health, quality, risk, invest, journal)
  cache.py               stale-while-revalidate cache
  sources/               reddit, stocktwits, news, market, extended-hours, apewisdom, apify,
                         yahoo_plus, sec, macro, calendars, earnings_moves, crypto
  engine/                scoring, smart_money, degen, alerts, portfolio, quotes, gaps,
                         market_calendar, performance, tuning, source_backtest, rotation,
                         report_card, data_health, quality, risk, investing, journal, jobs
  integrations.py        Discord / ntfy / desktop push, Claude briefs
  web/                   dashboard (index.html, app.js, learn.js glossary, icons)
  web/mods/              feature modules that plug into the UI via sf-registry.js
  seed/                  deterministic demo data (used offline and in tests)
tests/                   262 offline tests
docs/screenshots/        README images
```

Your data stays local and untracked: `config.yaml` (settings and keys), `data/stockfinder.db` (scans, portfolio, journal, long-term lots, alerts) and `data/stockfinder.log`.

## Development

```bash
python -m pytest -q tests     # 262 tests, fully offline (demo data, no network)
```

GitHub Actions runs the test suite and a JavaScript syntax check on every push. When nothing live is reachable, the app starts in **demo mode** with deterministic sample data. Accounts or alerts created in demo mode never leak into live tracking.

## Troubleshooting

* **Blank window:** the native window needs Microsoft Edge WebView2 (built into Windows 10/11). StockFinder falls back to an Edge app window automatically; check `data/stockfinder.log`.
* **"Reddit blocked → ApeWisdom/Apify":** Reddit rate-limited the anonymous scrape. ApeWisdom still covers Reddit, and the Apify fallback job runs if you've added a token.
* **An Apify job fails:** open it in Settings to see the error. Usually the Actor was renamed, wants different input fields, or you hit your monthly limit.
* **DEMO DATA badge:** nothing live was reachable at startup (firewall, VPN or offline). Restart once you're online.

See **[CHANGELOG.md](CHANGELOG.md)** for version history.
