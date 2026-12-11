# Creator Dashboard (creator-dashboard)

**English** | [한국어](README_KO.md)

A **local dashboard** that collects my channel and sales stats from seven sites every morning and shows them on one screen.
YouTube goes through the official API; the other sites are read from my own signed-in pages with the ego lite browser.
Every raw capture is kept (outside the repo), metrics go into SQLite, and a Python server bound to `127.0.0.1` serves the dashboard.

![Overview (fake numbers)](docs/images/screenshot-overview.png)

> The screenshots are **fake**: numbers come from a copy of the database scrambled with random scale factors and noise, and video, post, page and book titles are replaced with placeholders such as `[영상 제목 23]`.

![YouTube tab (fake numbers)](docs/images/screenshot-youtube.png)

![WikiDocs tab: daily total of three books with a metric switch (fake numbers)](docs/images/screenshot-wikidocs.png)

Information architecture:

![Information architecture](docs/images/design-ia.png)

## What it collects

| Site | Method | Main metrics |
|---|---|---|
| YouTube | Official API (Data v3 + Analytics, OAuth) | Daily views · watch time · net subscribers · traffic sources · per video |
| Instagram | Screen reading (post insights) | Followers · per-post views · interactions · saves · shares |
| WikiDocs | Screen reading (+ chart data) | Daily page views · visitors (from the page's chart data) · referrers · top pages per book |
| Naver Blog | Screen reading (stats iframe) | Daily views · visits · AI briefing citations |
| Naver AdPost | Screen reading | Daily impressions · clicks · revenue (per media) |
| Jakkawa | Screen reading | Monthly sales · settlement · per store |
| Bookk | Screen reading (Naver sign-in) | Revenue per sale · lifetime author revenue |

One site is one folder, `sites/<id>/`: `site.json` (pages and metrics) plus an extractor (`extract.py`); API sites add `collect.py`, and sites with history add `backfill.mjs`.

## Features

- **Daily collection at 10:30** (macOS launchd): once a day at human pace, no retry loops
- **Keeps every raw capture**: page text, full snapshots, screenshots (30 days) and downloads in `~/.cache/creator-dashboard/raw/`
- **Metrics by configuration**: cards, trends, tables and breakdown bars are all defined in `config/dashboard.json`, with no code changes
- **Backfill**: sites that show history on screen can be filled in one go (YouTube 1 year · AdPost and blog 90 days · Jakkawa by month)
- **Failure alerts**: expired sessions, layout changes, timeouts and a closed browser trigger a macOS notification and a Gmail message; days where everything succeeds stay quiet
- **One sign-in attempt**: when a session expires, it tries to sign in once per run. It never bypasses 2-step verification or captchas; it stops and alerts instead
- **Dashboard**: an overview (monthly revenue total, revenue sources, collection status, recent news) plus a tab with details for each site, over 7, 30 or 90 days
- **Metric switch**: a trend card can hold several metrics (for example views · watch time · net subscribers) and switch between them with buttons, set with `options` in `config/dashboard.json`

## Tech stack

- Python 3.13, **standard library only at runtime** (`sqlite3` · `http.server` · `urllib` · `smtplib`)
- ego lite browser scripts (`ego-browser nodejs`, bundled Node runtime)
- UI: dependency-free HTML, CSS and ES modules; charts are hand-drawn SVG
- Development: pytest · ruff · mypy, plus `node --test` for JS

## Setup and usage

```bash
python3.13 -m venv venv
source venv/bin/activate
pip install -r requirements-dev.txt    # for development and checks (not needed to run)
cp .env.example .env                   # alert mail and sign-in helper values (never commit)

python -u scripts/auth_setup.py google # first YouTube API consent; the token is stored outside the repo
python -m collector run                # collect (ego lite must be running)
python -m collector status             # last result and missing days per site
python -m collector backfill --site adpost --days 90
python -m server                       # http://127.0.0.1:8765/

scripts/install_launchd.sh --dry-run install          # daily 10:30 schedule (preview)
scripts/install_launchd.sh install-server             # keep the dashboard server running
scripts/verify.sh                                     # ruff · mypy · pytest · node · config · real-data leak check
```

## Adding a site

One site is one folder. The collector and server code stay unchanged.

1. `sites/<id>/site.json`: name, kind (`ego` for screen reading or `api`), sign-in signs and method, and the pages to read (URL, wait time, what to save: text, snapshot, screenshot, downloads). The schema is `SiteSpec` / `PageSpec` in `collector/types.py`, checked by `scripts/check_sites.py`. Account identifiers (channel ID, blog ID, book numbers) are written as `{variables}` with example values in `vars`; the real values go in `~/.cache/creator-dashboard/site_vars.json` (`{"<site id>": {"<variable>": "<value>"}}`), outside the repo.
2. `sites/<id>/extract.py`: `extract(bundle: RawBundle) -> list[Metric]` turns the saved raw pages into metrics (`key`, `ref_date`, `dims`, value). When the page layout changes and it cannot read the page, it raises `LayoutChanged`, so it never emits wrong values silently.
3. For API sites, `sites/<id>/collect.py` with `collect(ctx: ApiContext)`. If the site shows history, add `sites/<id>/backfill.mjs`.
4. Put **fake-number** fixtures in `tests/fixtures/<id>/` (`scripts/make_fixtures.py`) and write the extractor tests first.
5. Add cards, trends and tables to `config/dashboard.json` to show them on the dashboard. The dashboard's "Metric settings" screen lists the metric keys stored in the database and whether each one is in use.

```bash
python -m collector sites                    # check registration
python -m collector run --site <id>          # collect one site
python -m collector reextract --site <id>    # re-extract from saved raw pages
```

## Layout

```
collector/   collector: runs, raw storage, extraction, SQLite, alerts, backfill
browser/     ego lite scripts: open pages, save, detect sign-in screens
sites/       one folder per site (site.json · extract.py · collect.py · backfill.mjs)
server/      local dashboard server (config validation, computation, API) + static/ UI
config/      dashboard.json: dashboard field configuration
scripts/     checks, launchd, auth and fixture tools
tests/       pytest and node tests; fixtures/ hold fake numbers only
docs/        design documents: SPEC · PLAN · DESIGN (Korean)
```

The documents also mention TASKS, MEASURE and CLAUDE.md: those are working notes kept in a private repository and are not part of this copy.

## Personal data

Real numbers, raw captures, the database, tokens, logs and account identifiers (`site_vars.json`) all live outside the repo in `~/.cache/creator-dashboard/` (mode 700).
The repo holds code and **fixtures with fake numbers** only, and `scripts/check_leaks.py` checks for secrets, email addresses and traces of real data.

The dashboard server has no login: it binds to `127.0.0.1` and checks the Host header, but any local process or user on the same Mac can read it. Use it on a single-user machine.

## License

MIT. See [LICENSE](LICENSE).
