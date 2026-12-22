# Changelog

## Unreleased

- Added a Scoring lab with saved rankings, replay, coverage and matched forward returns against SPY.
- Fixed duplicate cashtags, cross-company sentiment, repeated posts and zero-mention failures. Separated market headlines from ticker news and matched daily mention sources.
- Updated the dashboard, Signals controls, ticker research brief and catalyst timeline. Broad index funds on the built-in list stay out of Degen plays.
- Aligned weight suggestions with fixed holding periods and walk-forward checks. The CLI and desktop launcher now share a connectivity check.
- Added optional loopback chat for Ask the desk.
- Scans finish much sooner when a source is down: Reddit is left alone once it rate-limits or blocks us, and Nasdaq and news feeds are skipped after repeated timeouts. Market headlines load alongside the social sources.
- Insider filings already read are kept in the database, so the first scan after a launch no longer downloads them again.
- The report card fetches price history in parallel and reuses what a scan downloaded. The Scoring lab comparison is cached until the next scan. A Nasdaq outage is no longer remembered as "no past earnings".
- The dashboard no longer renders twice, and typing in the Signals filter and glossary search stays smooth.

## 3.2.0 — 2026-12-22 · Same pages, much deeper

No new tabs. Every page that was already here does more.

**Ticker drawer**
- A real chart: candles or line, 1 month to 5 years, moving averages, Bollinger bands, RSI, MACD, volume, versus SPY, log scale, anchored VWAP and a measuring tool. Support and resistance zones, plus your own trades, plans, rating changes, insider buys, earnings and alerts marked on it.
- Technical read, volatility cone, seasonality, biggest gaps, past drawdowns, sector peers, options lab, earnings record and insider history. Sections fold, a jump bar moves between them, and the drawer can go wide.

**Signals, Degen, Social buzz**
- A typed screener (`score > 60 and rsi < 50 and trend = up`), saved screens and ten presets with live counts.
- "Why this score" splits a score into points earned and points missed, shows what changed since the last scan and what the next rating would take. Similar past setups show how they turned out.
- Degen cards itemize the risk score and add float rotation and what followed past spikes. Buzz plots chatter against price.

**Portfolio and Long-term**
- Portfolio lab: performance against SPY, volatility, beta, value at risk, risk share per holding, correlation clusters, stress tests, what-if trades and diversifier ideas.
- Sell-rule ladders per holding, bulk stops with a preview, tax-loss candidates, long-range projections and fee drag.

**Performance and Journal**
- Edge lab: calibration, information coefficient per component, edge decay, the cost of waiting, exit rules and an explorer, with multiple-testing corrections and sample-size warnings.
- Trade analytics, tags, weekly reviews, replay and plan odds in the Journal.

**Dashboard, Map, Compare, Crypto**
- A scored market regime with every reading shown and what followed past regimes. A morning brief that splits moves into market, sector and the stock itself. A sector rotation graph.
- More map modes and measures. Compare adds drawdowns, monthly returns, rolling correlation and price ratios. Crypto gets momentum and a link to stocks.

**Smart money and Earnings**
- Names where several kinds of smart money agree, insider and Congress track records, and an options lab with implied moves, skew, open interest, max pain and payoff diagrams.
- An earnings week view, a report-by-report history, and implied versus actual moves.

**Alerts and Watchlist**
- Your own alert rules: 26 conditions joined with all/any, with cooldowns, snooze and expiry. "Is it true right now?" and a backtest run before you save. 16 starting points.
- An inbox with grouping, bulk actions and a track record per alert kind.
- Watchlist groups, column sets, target distance, moves since you added a name, and how dropped names did.

**Ask the desk** now sees the chart read, score points, market regime and portfolio risk.

**Fixed**
- Accounts could fail with an error until restart on a brand-new database.
- "Today" profit and loss was calculated from today's value instead of yesterday's, which overstated moves.
- Demo scans and demo alerts could count in live tracking (report card, backtests, weight tuning, mention velocity, streaks, story, alerts).
- Demo journal and inbox entries could be created twice by two requests at once.
- A slow response for one ticker could replace the drawer you had opened since.
- A saved implied move could be overwritten after the report came out.
- An SEC outage was remembered for six hours as "no insider trades".
- Adding a ticker already on the watchlist erased its target and note.
- Leaving Portfolio, Social buzz or Crypto before it finished loading could draw it over the page you moved to.
- A holding's ticker, typed or from a CSV, could carry script into the page. Tickers are now checked on the way in and escaped on the way out.
- Removing a watchlist name and adding it back could set off a false "hit your target" alert.
- Share classes such as BRK.B found no Yahoo or SEC data.
- Two dashboard panels kept loading forever when their request failed.

**Under the hood**
- One shared price-history cache (`engine/bars.py`) and indicator module (`engine/ta.py`), and one chart kit (`viz.js`).

## 3.1.2 — 2026-12-21 · Copy pass

- Rewrote the app's text so it reads like a person wrote it: page subtitles, tooltips, Learn entries, empty states, toasts, alerts, Data health fixes, quest descriptions and the README. Mostly this meant swapping long dash-joined sentences for plain ones and dropping slogan-style lines. No behaviour changes.
- README now lists the current test count (385) and no longer mentions the removed Alpaca sandbox switch.

## 3.1.1 — 2026-12-21 · Housekeeping sweep

- **Smaller database over time:** signal rows older than 14 days drop their display-only fields (headlines, sample posts, sparkline). Report card, source backtests and tuning use none of those, so history is unchanged; the newest scans keep everything.
- Removed dead code: old Alpaca shims in `integrations.py` (Alpaca lives in `engine/brokerage.py`), an unused analyst helper, an unused Finnhub short-interest call, a stale report-card alias, and unused imports.
- Ticker blocklists de-duplicated. 385 tests.

## 3.1.0 — 2026-12-18 · One loop: discover → research → plan → act → monitor → review

- **Pipeline** (Yours → Pipeline): every ticker you've touched sits on one stage — Spotted, Researching, Planned, Holding, Review due, Done — worked out from your watchlist, journal, holdings and broker sync (no double entry). Each card shows one next step ("Write a plan", "Set a stop", "Log the buy", "Review the trade"). Pin or drop ideas; broad index funds get "Check in" instead of stop nags.
- **Trade inbox:** after a broker sync or Fidelity CSV import, new positions and share changes become questions: link the buy to your plan, log it as unplanned (the journal review grades that), or review a sale. Ignores an account's first sync, dividend reinvestment (<1%) and empty misreads. Read-only as always.
- **Today** at the top of the dashboard: one ranked list of what needs you: inbox items, stops and limits, earnings for things you hold, reviews due, Buy signals on names you follow, allocation drift, stale syncs, your next quest.
- **Your story** in the ticker drawer: a timeline of everything you've done with a ticker (first seen, rating changes, watchlist, plans, buys/sells, alerts, desk chats), plus one gold next-step button that matches the Pipeline.
- **Right-click any ticker** (or Shift+F10) for Open, Watch, Plan, Compare with SPY, Ask the desk, Copy.
- **Recently viewed** tickers in `Ctrl+K` and the drawer; Undo after removing a watchlist name; table sorts remembered; Esc closes only the top layer.
- Learn: new "Your workflow" category with "The investing loop in StockFinder" guide.
- Tests: 355 → 384.

## 3.0.1 — 2026-12-17 · Polish and hardening pass

An independent review of 3.0 plus a full click-through of every page at 2560, 2048 and 1280 wide.

**Security**
- The local server now refuses requests from other websites (cross-site requests and DNS-rebinding tricks). Before, any web page open while StockFinder ran could quietly change settings, swap keys or import fake positions.
- Ask the desk treats headlines, posts and notes strictly as data: text in them can no longer pose as instructions to the AI.
- Saved keys show as "••••••••" in Settings, and not even the last four characters are sent to the page.

**Accounts**
- Sell rules (stop, target, trailing stop) on synced holdings survive a sync that briefly misses a position.
- Options and CUSIP-numbered Treasuries / CDs in a Fidelity download now count toward account value (tagged "option" / "bond / CD", never copied to Portfolio). P/L uses Fidelity's cost totals, so options' ×100 multiplier is right.
- Generic CSVs with both "Price" and "Cost Basis Total" read price as the current price.
- The Alpaca sandbox switch is gone (it was the last trace of paper trading).
- Two accounts with the same name ("Individual") are told apart by their last digits.
- Setup steps note that SnapTrade and Alpaca keys should be treated like passwords.

**Report card (stricter)**
- Stock and SPY are always priced at the same moment; calls made outside market hours are bought at the next open, so overnight gaps no longer count as gains you couldn't get.
- Walk-forward uses fixed 10-day labels and drops training calls whose window overlaps the test period (no peeking at the future).
- The confidence range resamples whole weeks of calls, since calls held over the same days move together.
- Drawdown marks open calls to market every day, with realistic slot sizing.
- New 7th gate check: at most 5% of calls may be unpriced, so faded names can't quietly drop out (survivorship bias). Price history now covers a year and up to 1,000 tickers.

**Risk & numbers**
- With accounts linked and no account size set, risk sizing and exposure use holdings + linked cash instead of holdings alone.
- Broad-fund list: added Fidelity zero-fee and Freedom Index target-date funds; QQQ / VUG / SCHG removed, since they're mostly tech and should count toward tech concentration. The Accounts allocation warning ignores broad index funds.
- Holdings with no quote today show "—" instead of "+0.0%".

**Quality of life**
- The desktop window opens maximized (Settings → Open maximized); F11 toggles full screen.
- G-key page jumps: G then D/S/P/A/M/C/K/J/W/L/Q/R/H/T (press ? for the list).
- Sidebar fits without scrolling on 1440p at 125% scaling.
- Saving Settings no longer hides the Brokerage panel.
- Empty watchlist offers one-click adds from today's top signals.
- Crypto page gets a crypto map (24h / 7d).

## 3.0.0 — 2026-12-17 · Make it mine: new look, real accounts, no paper trading

A full redesign for big screens, a read-only link to real brokerage accounts, and four new tools. Built by a five-agent swarm, then merged and reviewed.

- **"Aurora desk" design.** Deep violet-ink base, jade/rose for gains and losses, a gold Scan button, and signal ratings coloured like loot tiers (Strong Buy legendary, Buy epic, Watch rare, Neutral common, Avoid poor). Bundled Bricolage Grotesque and Geist fonts (offline). Full-bleed layout with no width cap, extra columns at 2048–2560 px, balanced tile grids, a 72 px icon rail (`Ctrl+B`), a live market tape across the top bar, section-coloured panels and one quick page-enter reveal (off under reduced motion). CSS moved to `web/css/sf.css`.
- **Paper trading removed** everywhere: page, auto-trader, drawer button, commands, journal account, risk source, learning content. Old `paper_*` tables in existing databases are left untouched; old journal rows show as "Archived".
- **Report card grades the signal track record.** Every past non-degen Buy / Strong Buy call is treated as a hypothetical equal-weight buy held 10 trading days (configurable) and compared with SPY over the same window, minus a 0.20% cost. Same strict six-check gate; missing data still means "Not yet".
- **Accounts (read-only brokerage link).** SnapTrade Personal (free; connects Fidelity via OAuth) with signed requests and 15-minute auto-sync during market hours, Fidelity Positions CSV import (no keys), and Alpaca. Accounts strip, combined positions, allocation donut, today's movers. Synced positions mirror into Portfolio (manual holdings are never touched), so P/L, sell rules, risk limits and gap alerts work on real holdings. No order code exists anywhere.
- **Market map.** Squarified treemap of sectors (by index weight), your holdings (by value) or top signals (by score), coloured by 1D/1W/1M move.
- **Compare.** 2–5 tickers on one normalized chart (1M–5Y) with volatility, max drawdown, a correlation grid and StockFinder's own rating and quality. `Ctrl+K` → "compare nvda amd".
- **Signal streaks.** "On the Buy list 6 days running" — flame badges, a Streaks strip on Signals and a line in the ticker drawer.
- **Ask the desk.** AI analyst chat grounded in your scans, holdings, watchlist, alerts and journal, with a visible "what the desk could see" list, streaming answers, threads, and an "Ask the desk about $TK" button in the drawer. Always states the bear case; never gives buy/sell sizes.
- **Quests.** 19 habit achievements with rarity tiers and an adventurer level: set your risk size, plan before you buy, review trades, add stops, stay diversified, link an account. Never rewards trading volume, returns or degen plays.
- Risk: broad index funds (VTI, VOO, …) no longer trip the single-stock position limit.
- Tests: 299 → 338, plus a Node test for the treemap layout. Still zero network calls.

## 2.5.0 — 2026-12-12 · Decision-grade: prove it, filter it, size it, journal it

Built to make StockFinder usable for real decisions, without pretending it can make "good calls" by itself.

- **Strategy report card + "Ready for real money?" gate** (Performance and Paper pages). Grades the paper auto-trader with win rate, expectancy, profit factor and per-trade return vs SPY. Adds a bootstrap 90% confidence range and t-stat, signal forward returns by rating at 1/5/20 days, and a walk-forward check that tunes weights on older calls and tests them on newer, unseen ones. The verdict is strict: **Ready** only when every check passes; missing data always means **Not yet**.
- **Quality layer / Investor score.** A separate 0–100 score from profitability, growth, balance sheet, valuation and cash flow, with micro-cap and illiquidity flags. Buzz-only Strong Buy/Buy names below the quality bar are capped at Watch, with the reason shown. Quality badges in lists, a Company quality section in the ticker drawer, a dashboard panel and a leaderboard.
- **Risk tools.** 1%-rule position sizing with ATR-based stop suggestions and R-multiple targets, real and paper portfolio exposure by position and sector against your limits, a pre-trade check (limits, degen, low quality, earnings soon), and push alerts when your real portfolio breaks a limit.
- **Decision journal.** Trade plans with thesis, invalidation, entry/target/stop, emotion and a 9-point pre-trade checklist. **Ask the bear** has Claude argue against the trade. Reviews grade process separately from outcome (deserved success, bad break, dumb luck, poetic justice), with insights by emotion, confidence and checklist completeness, plus review reminders.
- **Long-term investing tab.** Lot-level tracking across 401(k), Roth/traditional IRA, HSA and taxable accounts. Includes target allocation with drift and a tax-friendly cash-only rebalance plan, a paycheck contribution planner with illustrative projections, short- vs long-term holding periods, FIFO/specific-lot sales and wash-sale warnings. No funds are recommended.
- **Data health page.** What every source delivered in each scan, a 0–100 scan trust score, and concrete fix hints (blocked Reddit, capped X results, stale Congress filters, bad Apify token), plus alerts when a source goes quiet.
- **Plugin architecture.** New features live in `web/mods/*.js` and `routes_<feature>.py`, wired in through a small registry (`sf-registry.js`) for pages, page hooks, drawer sections, list badges, commands, icons, glossary terms and alert kinds.
- Learning hub: about 60 new terms and 4 new guides. Tests: 158 → 299, fully offline (the suite now makes zero network calls).

## 2.4.0 — 2026-12-12 · 23/5 markets, paper trading, gap movers

- **23-hour market support.** Since Dec 6, 2026 the big US exchanges (Nasdaq, NYSE Arca, Cboe EDGX, MEMX, 24X) trade overnight, 9 PM–4 AM ET Sun–Thu. StockFinder now knows every session (overnight, pre-market, regular, after-hours), the 8–9 PM daily break, and NYSE holidays and 1 PM early closes through 2028. A top-bar chip shows the live session; Settings → Auto-scan has an optional **overnight** toggle (off by default, since overnight is under 1% of volume).
- **Overnight & gap movers.** A dashboard panel, ticker-drawer line and Watchlist "Ext. hrs" column show pre-market, after-hours and overnight moves for your holdings, watchlist and top signals, plus the gap at the open. Holdings and watchlist names that move ≥ 4% (configurable) raise an alert and a push notification.
- **Paper trading.** A new Paper tab with a fake-money account ($10k by default). Trade from the tab, the ticker drawer or `Ctrl+K`, or turn on the **auto-trader**: it buys signals matching your rules after each scan and exits on take-profit, stop-loss, a time limit or a downgrade. Tracks equity vs the S&P 500, win rate and max drawdown. Accounts created while offline (demo prices) are wiped automatically once the app is live.
- **Learning hub.** New Trading hours category, eight new terms (overnight session, extended hours, gaps, bid-ask spread, paper trading, slippage, max drawdown, benchmark) and a "Testing the signals with paper trading" guide.
- Tests: 54 → 158.

## 2.3.0 — 2026-12-11 · Speed pass

Same features, same look, much less waiting.

- **Tabs open instantly** thanks to a client-side stale-while-revalidate cache. Data older than 20 s refreshes quietly in the background and updates in place.
- **Every tab is pre-loaded** after launch and after each scan, on both the server and the window.
- **Slow analyses are cached.** Performance, Source backtest and Tuning went from ~7 s to ~1 ms once warm, and are persisted so a fresh launch shows the last result immediately.
- **Smaller responses:** gzip, plus a slimmer signals list (~550 KB → ~30 KB). The ticker drawer pre-loads on hover.
- **Parallel fetching** for the earnings calendar, watchlist and portfolio prices, and the drawer's fundamentals, options and SEC lookups.
- **Faster startup:** the online check pings its sources concurrently (worst case 18 s → ~4 s).
- Database index on scan rows; the latest scan is kept in memory.

## 2.2.0 — 2026-12-11 · Learning hub, backtests, rotation

- **Learning hub:** guides, a 70+ term glossary in plain language and flashcards. Every dotted label or `?` in the app explains itself on hover.
- **Which sources predict?** Per-source backtests compare tickers seen on each source with tickers not seen in the same scans, and report edge, t-stat and a verdict.
- **Earnings move tracker:** implied move from the ATM straddle vs the typical past move, with an implied-vs-actual record.
- **Sector rotation:** relative strength vs the S&P 500 for 15 sector ETFs, with inflow / outflow / reversal alerts.
- **Quality of life:** `Ctrl+K` command palette, `?` shortcuts, `←`/`→` in the drawer, quick-filter chips, badges, remembered filters, deep links.
- **Apify reliability:** async runs that keep partial results when a scrape times out.

## 2.1.0 — 2026-12-11 · Polish

- UI sweep: SVG icon set, layout fixes, "Since last scan" panel, watchlist target alerts.

## 2.0.0 — 2026-12-11 · Desktop app + Apify

- Pinnable Windows desktop app: native window, system tray, single instance, Start-menu shortcut.
- Apify jobs for X, TikTok, YouTube, congress trades, Finviz insider buys and a Reddit fallback.
- New free sources: ApeWisdom, Yahoo fundamentals and option chains, SEC EDGAR Form 4, CNN Fear & Greed, Nasdaq earnings, CoinGecko.
- Smart-money score component; background scans with progress; auto-scan scheduler; Discord / ntfy / desktop notifications; Claude "Explain this" briefs; Alpaca sync.

## 1.0.0 — 2026-08 · First version

- Reddit / StockTwits / news signal scanner with a 0–100 score, portfolio tracker with sell alerts, and a guardrailed Degen section.
