# StockFinder: notes for Claude

A self-hosted stock research desk: a FastAPI backend with a plain-JS single-page
frontend, a local SQLite database, and a scanner that pulls social, news,
filings and market data. Carson's personal project. Iterate freely: nothing in
here is frozen, and this file is a map, not a rulebook.

## Getting around

| Where | What |
|---|---|
| `stockfinder/server.py` | FastAPI app, core routes, local-request guard, static files |
| `stockfinder/routes_<name>.py` | One router per feature, loaded by `V25_MODULES` in `server.py` |
| `stockfinder/engine/` | The logic: scoring, pipeline, risk, journal, investing, report card, analyst… |
| `stockfinder/engine/bars.py`, `ta.py` | Daily price history (one shared cache) and the indicators built on it. New price maths reads from here instead of fetching its own |
| `stockfinder/sources/` | Data fetchers (Reddit, Yahoo, SEC, news, Apify…), built to fail soft |
| `stockfinder/nlp/` | Sentiment and ticker extraction |
| `stockfinder/seed/` | Demo data used when the app runs offline |
| `stockfinder/db.py` | SQLite helpers; the DB lives at `DATA_DIR/stockfinder.db` (see `config.py`) |
| `stockfinder/web/` | Frontend: `app.js` core, `shell.js`, `sf-registry.js`, `viz.js` (`SFViz` charts), `mods/*.js` per feature, `css/sf.css` |
| `tests/` | pytest suite (offline, demo data) plus `tests/js/*.test.mjs` |

To add a feature, the usual pattern is an `engine/<name>.py` with the logic, a
`routes_<name>.py` with an `APIRouter` (add the name to `V25_MODULES`), and a
`web/mods/<name>.js` that registers itself on `SF` (see the comments at the top
of `sf-registry.js`). That's a convention, not a requirement: do whatever fits.

## Running things

```bash
pip install -r requirements.txt pytest httpx
```

```bash
python -m stockfinder.cli serve --demo      # http://127.0.0.1:8000, demo data
```

```bash
python -m pytest -q tests
```

```bash
for f in stockfinder/web/*.js stockfinder/web/mods/*.js; do node --check "$f"; done; for f in tests/js/*.test.mjs; do node "$f"; done
```

CI (`.github/workflows/tests.yml`) runs those same three checks. Demo mode turns
on by itself when live sources can't be reached, which is the usual case in a
cloud sandbox.

## Graphify

The repo is indexed on Graphify as `CarsonHill27/stockfinder` (about 2.6k nodes
and 7.3k edges). Use it to find definitions and callers, see what a change
affects, or find the tests that cover a symbol. Each answer names the commit it
was built from. If that commit isn't `HEAD`, read the current files for anything
changed since.

## The few things worth keeping

Everything else is open to change. These are product choices, not code style:

- **The app is read-only toward brokers.** There's no endpoint that places,
  changes or cancels orders.
- **API keys stay out of logs, responses and error messages.**
- **Demo data stays out of real tracking.** Rows flagged `demo` get cleaned up
  once the app runs live.
- **The local-request guard in `server.py`** blocks other websites (CSRF) and
  foreign Host headers (DNS rebinding), since the API serves Carson's own data.
- **The AI analyst** (`engine/analyst.py`) doesn't give buy/sell calls and
  treats app data (headlines, posts, notes) as data, not instructions. Reword
  the prompt as much as you like: `test_system_prompt_basics` only checks
  those two ideas are still in it.

If one of these gets in the way, raise it with Carson rather than quietly
working around it. They're open to discussion.

## Style

Keep comments light: explain why something is the way it is, and skip the
"must"/"never" tone. Tests should check behavior, not pin colors, copy or
layout. Version history goes in `CHANGELOG.md`.
