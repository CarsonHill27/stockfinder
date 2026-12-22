<div align="center">

<img src="stockfinder/web/icons/icon-192.png" width="88" alt="StockFinder icon">

# StockFinder

**A self-hosted stock research desk that runs as a full-screen desktop app you can pin to your taskbar.**

![version](https://img.shields.io/badge/version-3.2.0-FFB338)
![python](https://img.shields.io/badge/python-3.10–3.14-3776ab)
![platform](https://img.shields.io/badge/platform-Windows%20·%20macOS%20·%20Linux-555)
![status](https://img.shields.io/badge/status-work%20in%20progress-orange)

<img src="docs/screenshots/dashboard.png" alt="StockFinder dashboard" width="100%">

</div>

StockFinder reads Reddit, StockTwits, X, TikTok, YouTube, news, SEC filings, congress trades and options flow, and scores every ticker it finds. Most of the rest of the app is there to keep that score from fooling you. A **quality layer** stops buzz alone from earning a "Buy". The **strategy report card** won't call the signals ready for real money until the statistics back it up. **Risk tools** size every position, and the **decision journal** grades your process separately from your luck. The **Long-term** tab covers the boring core of a portfolio: target mix, paycheck contributions, rebalancing and tax lots.

Everything runs locally. The server only listens on `127.0.0.1`, and your API keys never leave your machine.

> [!CAUTION]
> **Work in progress.** StockFinder is a personal project under active development. Its signals and scores have **not been tested with real money or real investing** yet. Finding out whether they hold up is what the strategy report card is for. Expect bugs, rough edges and breaking changes.

> [!WARNING]
> **Not financial advice.** StockFinder turns crowd chatter, filings and price action into signals so *your own* research goes faster. Sentiment can be gamed by pump campaigns, congress trades are disclosed weeks late, and options flow is often just hedging.

## What's in it

| Feature | What it does |
|---|---|
| **Pipeline & Today** | Every idea sits on one board, from Spotted to Reviewed, with one next step each. A trade inbox links broker-synced buys and sells back to your plans, and the Today list shows what needs you |
| **Linked accounts** | Read-only Fidelity (and other broker) sync through SnapTrade Personal, or drop in Fidelity's positions CSV. Accounts, positions and cost basis flow into Portfolio, risk and alerts. It never places orders |
| **Ticker drawer** | Candles or line up to 5 years with averages, Bollinger bands, RSI, MACD, support and resistance, and your own buys, plans and alerts marked on the chart. Plus a technical read, volatility cone, seasonality, past drawdowns, peers, options lab, earnings record and insider history |
| **Screener & score X-ray** | Type `score > 60 and rsi < 50 and trend = up and not degen` on Signals and save it. Every score opens into the points it earned, what held it back, what changed since the last scan and what the next rating would take. Past setups that looked similar show how they turned out |
| **Portfolio lab** | Performance against SPY, volatility, beta, value at risk, a risk share per holding, correlation clusters, stress tests against past sell-offs, what-if trades, bulk stops, tax-loss candidates and long-range projections |
| **Edge lab** | Asks whether the signals predict anything: calibration by score band, information coefficient per component, how fast an edge fades, what waiting a day costs, which exits would have worked, and your own trades against their plans |
| **Market regime & rotation** | A scored risk-on / risk-off model with every reading shown and what followed past regimes, a sector rotation graph, and a morning brief that splits each move into market, sector and the stock itself |
| **Market map & Compare** | A full-screen treemap of sectors, your holdings or scanned stocks, coloured by any of several measures; multi-ticker charts with drawdowns, monthly returns, rolling correlation and price ratios |
| **Ask the desk** | Ask a local model or Claude about scans, charts, portfolio risk, the market regime, watchlist and journal |
| **Scoring lab** | Compare seven rankings on the same scan, review saved picks and measure forward returns against SPY |
| **Quests** | MMO-style achievements for good habits like sizing, journaling, diversifying and reviewing. Nothing rewards trading volume or returns |
| **Multi-source signals** | Reddit, ApeWisdom, StockTwits and 23 news feeds, plus X, TikTok, YouTube, congress trades and Finviz insider buys through Apify |
| **0–100 Signal Score** | Six components (volume, velocity, social and news sentiment, momentum, smart money), with weights you can tune from forward returns |
| **Smart money** | SEC Form 4 insider buys, congress trades, unusual options activity and analyst stance |
| **Ready for real money?** | A report card that grades the **signal track record**. Each past Buy / Strong Buy counts as a hypothetical equal-weight buy held 10 trading days and compared with SPY after costs. You get win rate, expectancy, an equity curve, bootstrap confidence ranges, walk-forward checks and a strict readiness gate |
| **Quality layer** | A separate 0–100 Investor score built from profitability, growth, balance sheet, valuation and cash flow. Names with buzz and weak fundamentals get their rating capped |
| **Risk tools** | 1%-rule position sizing with ATR-based stops, position and sector exposure limits, and a pre-trade check |
| **Decision journal** | Trade plans with a pre-trade checklist, a devil's advocate ("Ask the bear"), and grading that keeps process and outcome apart |
| **Long-term investing** | Lot-level tracking across 401(k), IRA and taxable accounts, target allocation and rebalancing, a paycheck investing planner, holding periods and wash-sale warnings |
| **Data health** | What each source delivered in every scan, a scan trust score, and specific fixes when a feed is blocked or capped |
| **23/5 market hours** | Overnight, pre-market and after-hours sessions, NYSE holidays, and gap-at-open alerts |
| **Performance tracking** | How past calls did, per-source backtests ("does TikTok predict anything?") and weight tuning |
| **Alerts** | Built-in stops, targets, sentiment flips, sector rotation and gaps, plus your own rules from 26 conditions that you can backtest before saving. Sent to Windows, Discord or your phone (ntfy) |
| **Learning hub** | 200+ plain-language terms, guides and flashcards. Hover any dotted label in the app to see what it means |
| **Speed** | Stale-while-revalidate caching, prefetching and gzip, so switching tabs takes about 30 ms |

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

1. **Build the app once:** double-click **`build_exe.bat`**. The first build takes a couple of minutes and puts **`StockFinder.exe`** in the folder.
2. **Launch** `StockFinder.exe`. It opens in its own window and adds a tray icon and a Start-menu entry.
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

On Windows, `start.bat` runs from source with a console that shows errors; `run.sh` does the same on macOS/Linux. Builds and the Python environment live in `%LOCALAPPDATA%\StockFinder`, outside OneDrive, because OneDrive locks files mid-sync and breaks PyInstaller.
</details>

## Configuration

Settings and database files live in a private user folder outside the source tree. Settings use built-in defaults until saved. Use **Settings** or copy `config.example.yaml` to `config.yaml` in that folder.

| Platform | Default storage folder |
|---|---|
| Windows | `%LOCALAPPDATA%\StockFinderData` |
| macOS | `~/Library/Application Support/StockFinder` |
| Linux | `$XDG_DATA_HOME/stockfinder` or `~/.local/share/stockfinder` |

Set `STOCKFINDER_HOME` to an absolute directory to use a separate profile. Desktop and CLI share the same profile by default. For an older installation, close the app and back up the old `data` directory and `config.yaml`. Move both into the new profile before first launch. If the destination already contains data, use a separate profile to avoid overwriting it.

| Key / service | Needed? | Unlocks |
|---|---|---|
| — | no | Reddit, ApeWisdom, StockTwits, news, Yahoo fundamentals & options, SEC EDGAR, Fear & Greed, Nasdaq earnings, CoinGecko |
| Apify token | optional | X, TikTok, YouTube, congress trades, Finviz insider buys, Reddit fallback |
| Finnhub | optional (free) | better earnings calendar |
| Anthropic API key | optional | **Ask the desk**, **Ask the bear**, and **Explain this** (a bull / bear / what-to-check brief per ticker) |
| Fidelity positions CSV | no key | **Accounts** page: drop in Fidelity's Positions download to see every account and mirror it into Portfolio |
| SnapTrade Personal API key | optional (free for personal use) | automatic, read-only Fidelity (and other broker) sync every 15 min during market hours |
| Alpaca | optional (free) | read-only position sync |
| Discord webhook / ntfy topic | optional | push alerts to a channel or your phone |

<details>
<summary><b>Keeping Apify cheap</b></summary>

Each Apify source is a **job** (Settings → Apify) with an Actor, an input, a refresh interval and a max item count. Results are cached, so a 30-minute auto-scan doesn't pay for the same tweets twice.

* **Quick** scans never call Apify (cache only)
* **Standard** refreshes due jobs in the background, and the next scan uses the fresh data
* **Deep / Max** wait for due jobs to finish

`max_items` caps results per run, and **Max $ per run** is a hard spend cap that Apify enforces. Inputs support placeholders: `{cashtags}`, `{tickers}`, `{cashtag_query}`, `{today}`, `{days_ago_7}`, `{days_ago_30}`.
</details>

## How the score works

Every ticker gets a 0–100 **Signal Score**:

| Component | Measures |
|---|---|
| Mention volume | how much chatter, across every platform (log-scaled) |
| Mention velocity | ApeWisdom’s day-over-day counts, otherwise matching sources at the same depth 22–26 hours earlier |
| Social sentiment | VADER + a WSB slang lexicon, with StockTwits bull/bear labels |
| News sentiment | tone of real headlines |
| Price momentum | 5-day / 1-month / 3-month returns |
| Smart money | insider buys, congress buys, unusual call flow, analyst stance |

Ratings: **Strong Buy** ≥ 75 · **Buy** ≥ 60 · **Watch** ≥ 45 · **Neutral** ≥ 30 · **Avoid**.
High-risk meme names go in a separate **Degen** section with risk tiers and position-size warnings.

The **Performance** tab uses the report card’s holding period for weight tuning. It removes overlapping training outcomes before testing on newer calls. The app and CLI only apply the tested weights when validation passes on live history. Demo results are illustrative.

### Scoring lab

Run a new scan, then open **System → Scoring lab**. Switch between the original signal, attention, opportunity, day, swing, long term and speculation rankings. The original six-factor signal still sets ratings, subject to the company quality cap. The experimental models do not change alerts or place trades.

Opportunity starts at 50. Company quality carries 30% of the weight, momentum 20%, one-month strength relative to SPY 15%, insider trades 10%, options 10%, news 10% and social sentiment 5%. Missing factors contribute zero movement. Coverage is the sum of available factor weights. A high percentage only means more inputs were observed. Open a ticker for the research brief, missing evidence and dated catalysts.

The replay selector uses the next market open after each eligible live scan. The lab keeps the first scan for each of the last 60 eligible opens and evaluates each model's five highest-ranked priced symbols over 1, 5, 10 and 20 trading sessions. Results use gross open-to-open returns with matching SPY prices. Repeated names and overlapping windows make observations dependent. Check priced versus eligible counts. Old scans without saved model scores and demo scans are excluded.

### Optional local chat

If you already run a local chat completions server, set `desk_local_model` to its installed model name and `desk_local_port` to its port in `config.yaml`, then restart StockFinder. Ask the desk sends the question, conversation and selected app context to `http://127.0.0.1:<port>/v1/chat/completions`. Choose a trusted server configured for local inference. The app disables redirects and environment proxies for this request. A local failure never retries through Claude. Leave the model empty to use the existing Claude or demo path. Separate Claude features such as Explain this still require their own key.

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
tests/                   741 offline tests
docs/screenshots/        README images
```

The private user folder contains `config.yaml` (settings and keys), `data/stockfinder.db` (scans, portfolio, journal, long-term lots, alerts) and `data/stockfinder.log`.

## Development

```bash
python -m pytest -q tests     # 741 tests, fully offline (demo data, no network)
```

GitHub Actions runs the test suite and a JavaScript syntax check on every push. When nothing live is reachable, the app starts in **demo mode** with deterministic sample data. Accounts or alerts created in demo mode never carry over into live tracking.

## Troubleshooting

* **Blank window:** the native window needs Microsoft Edge WebView2 (built into Windows 10/11). If it's missing, StockFinder opens an Edge app window instead. Check `data/stockfinder.log`.
* **"Reddit blocked → ApeWisdom/Apify":** Reddit rate-limited the anonymous scrape. ApeWisdom still covers Reddit, and the Apify fallback job runs if you've added a token.
* **An Apify job fails:** open it in Settings to see the error. Usually the Actor was renamed, wants different input fields, or you hit your monthly limit.
* **DEMO DATA badge:** nothing live was reachable at startup (firewall, VPN or offline). Restart once you're online.

See **[CHANGELOG.md](CHANGELOG.md)** for version history.
