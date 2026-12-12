<div align="center">

<img src="stockfinder/web/icons/icon-192.png" width="88" alt="StockFinder icon">

# StockFinder

**A self-hosted stock signal scanner, portfolio tracker and paper-trading lab that runs as a desktop app you can pin to your taskbar.**

[![tests](https://github.com/CarsonHill27/stockfinder/actions/workflows/tests.yml/badge.svg)](https://github.com/CarsonHill27/stockfinder/actions/workflows/tests.yml)
![version](https://img.shields.io/badge/version-2.4.0-4c8dff)
![python](https://img.shields.io/badge/python-3.10–3.14-3776ab)
![platform](https://img.shields.io/badge/platform-Windows%20·%20macOS%20·%20Linux-555)
![status](https://img.shields.io/badge/status-work%20in%20progress-orange)

<img src="docs/screenshots/dashboard.png" alt="StockFinder dashboard" width="100%">

</div>

StockFinder reads Reddit, StockTwits, X, TikTok, YouTube, news, SEC filings, congress trades and options flow. It scores every ticker it finds, tracks your portfolio with automatic sell alerts, and lets you **paper-trade the signals** to see whether they actually make money. Everything runs locally: the server only listens on `127.0.0.1`, and your API keys never leave your machine.

> [!CAUTION]
> **Work in progress.** StockFinder is a personal project under active development. Its signals, scores and auto-trader have **not been tested with real money or real investing** yet. The paper-trading tab exists precisely to find out whether they hold up. Expect bugs, rough edges and breaking changes.

> [!WARNING]
> **Not financial advice.** StockFinder turns crowd chatter, filings and price action into signals so *your own* research goes faster. Sentiment can be gamed by pump campaigns, congress trades are disclosed weeks late, and options flow is often just hedging.

## Highlights

| | |
|---|---|
| 📡 **Multi-source signals** | Reddit, ApeWisdom, StockTwits, 23 news feeds, plus X / TikTok / YouTube / congress / Finviz insider buys via Apify |
| 🧮 **0–100 Signal Score** | Six components (volume, velocity, social & news sentiment, momentum, smart money), self-tuning from forward returns |
| 🏦 **Smart money** | SEC Form 4 insider buys, congress trades, unusual options activity, analyst stance |
| 🧪 **Paper trading** | Fake-money account with a rule-based auto-trader, equity curve vs the S&P 500, win rate and max drawdown |
| 🌙 **23/5 market aware** | Overnight, pre-market and after-hours sessions, NYSE holidays, and gap-at-open alerts |
| 📊 **Proves itself** | Performance tracking, per-source backtests ("does TikTok actually predict anything?") and weight tuning |
| 🔔 **Alerts anywhere** | Take-profit, stop-loss, trailing stop, sentiment flips, watchlist targets, sector rotation, gaps. Sent to Windows, Discord or your phone (ntfy) |
| 📚 **Learning hub** | 80+ plain-language terms, guides and flashcards; hover any dotted label in the app to learn what it means |
| ⚡ **Fast** | Stale-while-revalidate caching, prefetching and gzip, so tab switches take ~30 ms |

## Screenshots

| Signals | Ticker drawer |
|---|---|
| <img src="docs/screenshots/signals.png" alt="Signals table"> | <img src="docs/screenshots/ticker-drawer.png" alt="Ticker drawer"> |
| **Paper trading** | **Smart money** |
| <img src="docs/screenshots/paper.png" alt="Paper trading"> | <img src="docs/screenshots/smart-money.png" alt="Smart money"> |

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
| Alpaca | optional (free) | read-only portfolio sync |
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
  server.py              FastAPI app (+ routes_movers.py, routes_paper.py)
  cache.py               stale-while-revalidate cache
  sources/               reddit, stocktwits, news, market, extended-hours, apewisdom, apify,
                         yahoo_plus, sec, macro, calendars, earnings_moves, crypto
  engine/                scoring, smart_money, degen, alerts, portfolio, paper, gaps,
                         market_calendar, performance, tuning, source_backtest, rotation, jobs
  integrations.py        Discord / ntfy / desktop push, Claude briefs, Alpaca
  web/                   dashboard (index.html, app.js, learn.js glossary, icons)
  seed/                  deterministic demo data (used offline and in tests)
tests/                   158 offline tests
docs/screenshots/        README images
```

Your data stays local and untracked: `config.yaml` (settings and keys), `data/stockfinder.db` (scans, portfolio, paper trades, alerts) and `data/stockfinder.log`.

## Development

```bash
python -m pytest -q tests     # 158 tests, fully offline (demo data)
```

GitHub Actions runs the test suite and a JavaScript syntax check on every push. When nothing live is reachable, the app starts in **demo mode** with deterministic sample data. Accounts or alerts created in demo mode never leak into live tracking.

## Troubleshooting

* **Blank window:** the native window needs Microsoft Edge WebView2 (built into Windows 10/11). StockFinder falls back to an Edge app window automatically; check `data/stockfinder.log`.
* **"Reddit blocked → ApeWisdom/Apify":** Reddit rate-limited the anonymous scrape. ApeWisdom still covers Reddit, and the Apify fallback job runs if you've added a token.
* **An Apify job fails:** open it in Settings to see the error. Usually the Actor was renamed, wants different input fields, or you hit your monthly limit.
* **DEMO DATA badge:** nothing live was reachable at startup (firewall, VPN or offline). Restart once you're online.

See **[CHANGELOG.md](CHANGELOG.md)** for version history.
