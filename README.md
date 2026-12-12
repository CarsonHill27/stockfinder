# 📈 StockFinder v2.4

A self-hosted stock signal scanner, portfolio tracker and sell-alert engine that runs
as a **desktop app you can pin to your taskbar**. It reads Reddit, StockTwits, X,
TikTok, YouTube, news, SEC filings, congress trades and options flow, scores every
ticker it finds, tracks your portfolio with automatic sell alerts, and keeps a
separate, guardrailed **🎰 Degen** section for the lottery tickets.

> **Not financial advice.** This turns crowd chatter, filings and price action into
> signals so *your own* research goes faster. Sentiment can be gamed by pump campaigns,
> congress trades are disclosed weeks late, and option flow is often just hedging.

---

## Quick start (Windows)

1. **Build the app once:** double-click **`build_exe.bat`**. It takes a couple of minutes
   the first time and drops **`StockFinder.exe`** in this folder.
2. **Launch** `StockFinder.exe`. It opens in its own window, puts an icon in the system
   tray, and adds itself to the Start menu.
3. **Pin it:** right-click the StockFinder icon on the taskbar → **Pin to taskbar**.
4. Open **⚙ Settings** and paste your **Apify token**. That turns on X, TikTok, YouTube,
   congress trades and Finviz insider buys.
5. Hit **⟳ Scan** (or press `S`).

Closing the window **hides it to the tray** so auto-scans and alerts keep running.
Right-click the tray icon → **Quit** to really exit. A second launch (for example
clicking the pinned icon) just brings the existing window back.

**Developing / debugging?** `start.bat` runs from source with a console window that shows
errors. `run.sh` is the macOS/Linux equivalent.

> The build happens in `%LOCALAPPDATA%\StockFinder`, outside OneDrive, because OneDrive
> locks files mid-sync and breaks PyInstaller with *"Access is denied"*.

---

## What it pulls

| Source | Needs | What it adds |
|---|---|---|
| Reddit posts + comments (39 subs) | nothing | the core chatter signal |
| **ApeWisdom** | nothing | Reddit + 4chan mention leaderboard with counts from 24h ago. It gives instant velocity, and it keeps working when Reddit blocks direct scraping |
| StockTwits | nothing | ticker-tagged posts with explicit bull/bear labels |
| 23 news RSS feeds + per-ticker news | nothing | news mentions and sentiment |
| **Yahoo fundamentals** | nothing | short % of float, float, market cap, analyst target and rating, next earnings date |
| **Yahoo option chains** | nothing | unusual options activity (volume ≫ open interest), call/put skew |
| **SEC EDGAR Form 4** | nothing | insider open-market buys and sells, plus S-1/S-3/424B dilution filings |
| **CNN Fear & Greed**, indexes, sectors | nothing | market regime panel |
| **Nasdaq earnings calendar** | nothing | who's reporting this week, with your holdings flagged |
| **CoinGecko** | nothing | crypto tab |
| **Apify → X / Twitter** | Apify token | cashtag chatter for your top tickers |
| **Apify → TikTok, YouTube** | Apify token | what retail is being sold on video |
| **Apify → Congress trades** | Apify token | STOCK Act disclosures |
| **Apify → Finviz insider buys** | Apify token | latest insider purchases market-wide |
| **Apify → Reddit fallback** | Apify token | runs only if direct Reddit is blocked |
| Finnhub | free key | better earnings calendar |
| Anthropic (Claude) | API key | **✨ Explain this**: a bull/bear/what-to-check brief per ticker |
| Alpaca | free key | one-click read-only portfolio sync |
| Discord webhook / ntfy | URL / topic | push alerts to your phone |

### Apify, and keeping it cheap

Each Apify source is a **job** (Settings → Apify) with an Actor, an input, a refresh
interval and a max item count. Results are cached, so a 30-minute auto-scan doesn't
re-buy the same tweets. How the scan depth uses them:

* **Quick**: never calls Apify, uses the cache only
* **Standard**: refreshes due jobs **in the background**, so this scan uses the cache and the next scan picks up the fresh data
* **Deep / Max**: waits for due jobs to finish (can take a few minutes)

On top of that, `max_items` caps results per run, and **Max $ per run** is a hard spend
cap that Apify enforces. The Settings header shows this month's Apify spend.

Inputs can use placeholders: `{cashtags}` → `["$NVDA","$TSLA",…]` from your last scan's
top names, `{tickers}`, `{cashtag_query}` (`"$NVDA OR $TSLA"`), `{today}`,
`{days_ago_7}`, `{days_ago_30}`. To swap an Actor, open the job, change the
Actor name and input JSON, then press **▶ Run now**. The result shows which fields came
back. The normaliser looks for common field names (`text`, `likeCount`, `diggCount`,
`url`, `ticker`, …), so most scrapers drop in without code changes.

---

## The score

Every ticker gets a 0–100 **Signal Score** from six components:

| Component | What it measures |
|---|---|
| Mention volume | how much chatter, across all platforms (log-scaled) |
| Mention velocity | chatter now vs the last scan (or ApeWisdom's 24h-ago count on first sight) |
| Social sentiment | VADER + WSB slang lexicon, with StockTwits bull/bear labels |
| News sentiment | tone of real headlines |
| Price momentum | 5-day / 1-month / 3-month returns |
| **Smart money** *(new)* | insider buys, congress buys, unusual call flow, analyst stance |

Ratings: Strong Buy ≥ 75 · Buy ≥ 60 · Watch ≥ 45 · Neutral ≥ 30 · Avoid.

**Smart money** never punishes missing data. No filings means a neutral score, not a
negative one. Insider *sells* count at a quarter of the weight of buys, because insiders
sell for many boring reasons and buy for basically one.

The **📊 Performance** tab measures how past calls actually did, and the tuner suggests
new weights from those forward returns, with an out-of-sample check before you apply
them. History from before v2 has no smart-money value, so it's back-filled as neutral
rather than thrown away.

**Degen** flags now also consider real short interest (≥ 20% of float) and unusual call
buying, and the risk score adds penalties for dilution filings and extreme short interest.

---

## Tabs

**Dashboard** shows market regime, Fear & Greed, index and sector heatmap, your P/L,
top signals, alerts, **what changed since the last scan** (new names, upgrades,
downgrades, mention surges), this week's earnings and smart-money leaders.
**Signals** is the full sortable table, filterable by score, rating and the source a
ticker was seen on. **Degen** has risk-tiered cards with position-size warnings.
**Social buzz** shows the ApeWisdom leaderboard, the biggest attention gainers,
per-platform top tickers and a live feed. **Smart money** lists insider trades, congress
trades and unusual options. **Earnings**, **Crypto**, **Portfolio** (with Alpaca sync),
**Watchlist** (with targets), **Alerts**, **Performance** and **Settings** round it out.

Click any ticker anywhere for the full drawer: chart, fundamentals, signal breakdown,
where it's being talked about, insider/congress trades, option flow, SEC filings, posts,
news, and ✨ Explain this.

Keyboard: `Ctrl+K` search · `S` scan · `1`–`9` switch tabs · `Esc` close drawer.

---

## New in v2.4 — 23/5 markets, paper trading, gap movers

- **23-hour market support.** Since Dec 6, 2026 the big US exchanges trade 9 PM–4 AM ET overnight (Sun–Thu) on top of pre-market, regular hours and after-hours. The app now knows every session, the 8–9 PM daily break, and NYSE holidays / 1 PM early closes through 2028. A chip in the top bar shows the live session; Settings → Auto-scan has an optional **overnight** toggle (off by default — overnight is under 1% of volume).
- **Overnight & gap movers** (dashboard panel, ticker drawer, Watchlist "Ext. hrs" column): pre-market, after-hours and overnight moves for your holdings, watchlist and top signals, plus the gap at the open. Holdings/watchlist names that move ≥ 4% (configurable) raise an alert and a push notification.
- **Paper trading** (new Paper tab): a fake-money account ($10k default) to test whether the signals actually make money. Trade manually from the tab, the ticker drawer or Ctrl+K, or turn on the **auto-trader**: it buys signals matching your rules after each scan and exits on take-profit, stop-loss, a time limit or a downgrade. Tracks equity vs the S&P 500, win rate and max drawdown. Accounts made while offline (demo prices) are wiped automatically once the app is live.
- **Learning hub:** new Trading hours category and terms (overnight session, extended hours, gaps, bid-ask spread, paper trading, slippage, max drawdown, benchmark) plus a "Testing the signals with paper trading" guide.

## New in v2.3 — speed pass

Same features, same look, much less waiting:

- **Tabs open instantly.** The window remembers what each tab last showed. Switching tabs repaints immediately; if the data is more than 20 s old it quietly refreshes in the background and updates in place.
- **Every tab is pre-loaded** right after launch (and again after each scan), both in the window and on the server, so the first click on Buzz / Earnings / Performance doesn't wait on Yahoo, Nasdaq or SEC.
- **Slow analyses are cached.** Performance, Source backtest and Tuning re-priced every ticker in history on each visit (several seconds). They are now computed once, kept for 15 min, and saved to the database so even a fresh launch shows the last result immediately.
- **Smaller downloads.** Responses are gzip-compressed and the signals list no longer carries each ticker's posts/news/trades (the drawer fetches those). The list went from ~550 KB to ~30 KB.
- **Ticker drawer pre-loads on hover**, so it usually opens already filled.
- **Parallel fetching** for the earnings calendar (10 days at once), watchlist and portfolio prices, and the drawer's fundamentals + options + SEC lookups.
- **Faster startup.** The online check pings its three sources at the same time while the app loads, instead of one after another (worst case went from 18 s to ~4 s).
- **Database index** on scan rows, and the latest scan is kept in memory instead of re-parsed on every request.

## New in v2.2

* **📚 Learning hub** (sidebar → Learn, or `G` then `L`): guides, a searchable glossary of
  70+ terms in plain language (what it is, why StockFinder cares, what to watch out for), and
  flashcards that track what you know. Every **dotted label** or **?** in the app shows a
  one-line definition on hover and opens the full card on click.
* **Which sources predict?** (Performance tab): compares tickers *seen* on each source (X,
  TikTok, YouTube, Reddit, StockTwits, news, smart money, unusual options…) with tickers
  *not seen* in the same scans, and reports the edge, a t-stat and a verdict. Use it to decide
  which Apify jobs are worth paying for.
* **Earnings move tracker** (Earnings tab): the move options are pricing (ATM straddle),
  the typical past move around report dates, a rich/cheap ratio, and an implied-vs-actual
  record that builds itself as reports pass.
* **Sector rotation**: relative strength vs the S&P 500 for 15 sector ETFs; inflow /
  outflow / reversal states on the dashboard heatmap (new 1D / 1W / 1M / vs S&P modes) and
  a rotation panel. Alerts fire only when a sector *changes* state.
* **Quality of life:** `Ctrl+K` is now a command palette (tickers, pages, actions, glossary),
  `?` shows shortcuts, `←`/`→` step through tickers in the drawer, quick-filter chips on
  Signals (spike, smart money, unusual options, earnings ≤7d, new, mine), held/watch/new/earn
  badges, filters and sort remembered, Settings quick-nav, deep links (`#learn/iv_crush`).
* **Apify reliability:** jobs now start, get polled, and keep partial results when a slow
  scrape times out. v2.0's 5-minute cap was killing the Reddit fallback.

---

## Auto-scan & notifications

Settings → **Auto-scan** runs scans on an interval, by default only during US market
hours. Each scan can notify you about:

* sell alerts on your holdings (take-profit, stop-loss, trailing stop, sentiment flip)
* names that just became **Strong Buy**
* watchlist names hitting your target price (crossing it in either direction)
* sector rotation shifts
* degen mention spikes (off by default)

Notifications go to Windows (from the tray), a **Discord** channel webhook, and/or
**ntfy** (free phone push: install the ntfy app and subscribe to your topic).
**Send test** checks every channel.

Turn on **Launch at Windows startup** and it starts quietly in the tray when you log in.

---

## Files

```
StockFinder.exe        the app (after build_exe.bat)
config.yaml            your settings. The app writes this; editing by hand is fine too
data/stockfinder.db    scans, signals, portfolio, alerts, Apify cache
data/stockfinder.log   log output from the windowed app
launcher.py            desktop shell: single instance, server, tray, window
stockfinder/
  scan.py              orchestrator
  sources/             reddit, stocktwits, news, market, apewisdom, apify, yahoo_plus,
                       sec, macro, calendars, earnings_moves, crypto, http
  engine/              scoring, smart_money, degen, alerts, portfolio, performance,
                       tuning, source_backtest, rotation, jobs (background scans + scheduler)
  integrations.py      Discord / ntfy / desktop push, Claude briefs, Alpaca
  server.py            FastAPI API
  web/                 dashboard (index.html, app.js, learn.js glossary, PWA manifest, icons)
```

The server only listens on `127.0.0.1`, so nothing is reachable from your network.
API keys live in `config.yaml` on your machine and are masked in the UI.

### CLI (from source)

```
python -m stockfinder.cli scan --depth deep     # scan in the terminal
python -m stockfinder.cli serve                 # browser-only server
python -m stockfinder.cli tune                  # weight-tuning report
python launcher.py --tray | --browser | --server
python -m pytest -q                             # 52 tests
```

---

## Troubleshooting

* **The window is blank or doesn't open.** The native window needs Microsoft Edge
  WebView2, which ships with Windows 10/11. If it's missing, StockFinder falls back to an
  Edge app window automatically. Check `data/stockfinder.log`.
* **"Reddit blocked → ApeWisdom/Apify"** in the source line. Reddit rate-limited the
  anonymous scrape. ApeWisdom still covers Reddit, and the Apify Reddit fallback job runs
  if you've added a token.
* **An Apify job fails.** Open it in Settings to see the error. Common causes: the Actor
  was renamed, it needs different input fields (check its page via **Actor page ↗**), or
  you've hit your monthly limit.
* **DEMO DATA badge.** Nothing live was reachable when the app started (firewall, VPN or
  offline). Restart once you're online.
