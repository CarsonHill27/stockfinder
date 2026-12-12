# Changelog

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
