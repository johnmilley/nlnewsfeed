# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

"the scoff" (tagline "a good feed of NL news") is a static site generator that aggregates RSS
feeds and a few scraped/API sources from Newfoundland & Labrador news outlets into a
single HTML page. It runs on a 15-minute cron via GitHub Actions and deploys to GitHub
Pages. It is also an installable PWA (manifest + service worker) with offline support.

## Build & Run

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python build.py
```

Output goes to `output/`: `index.html`, `search.html`, `status.html`, `request.html`, `feed.xml`, `style.css`, `manifest.json`,
`sw.js`, `logos/`, `icons/` and `data/` (per-year archive JSON + `years.json`).
There are no tests.

## Architecture

**Single-script build** (`build.py`):
1. Loads sources from `sources.json`.
2. Loads the article archive from `data/articles.json` (the running cache, committed to the repo).
3. Fetches fresh items: RSS via `feedparser`/`requests`; `scrape_url` sources are HTML-scraped
   with BeautifulSoup (GovNL releases); `wp_api_url` sources use the WordPress REST API, for
   sites that have turned off RSS (The Telegram, slug `saltwire`: SaltWire closed Nov 2026; categories are NL news, politics,
   local business, Corner Brook and rural NL).
4. Normalizes each article to `title, link, published, source_name, source_slug, summary`.
5. Converts timestamps to Newfoundland time (`zoneinfo` America/St_Johns, in `to_nl_time`).
   Sources are fetched in parallel; links that aren't http(s) become `#`.
6. Merges fresh into the archive (`merge_articles`), deduping by normalized link, or by
   title + summary within 72h for reposts from `news` sources. Podcast episodes that share
   a landing-page link fall back to exact title + time. The existing archive goes through
   the same pass, so older duplicates collapse too. First-seen time wins; latest headline wins.
7. Writes the full archive back to `data/articles.json`.
8. Renders `templates/index.html` (last 7 calendar days, grouped by date; only today is
   expanded unless a single source is picked), `templates/search.html` and
   `templates/request.html` (the add-an-outlet form, sent via Web3Forms with the access key in
   env `WEB3FORMS_KEY`, set from the repo variable of that name in CI) via Jinja2.
   Every page includes `templates/_analytics.html`: the Cloudflare Web Analytics beacon
   when env `CF_ANALYTICS_TOKEN` (repo variable) is set, nothing otherwise.
   `write_feed` writes `feed.xml`, RSS of the newest 100 articles (headline, link, source, time; no
   summaries), with absolute URLs on `SITE_URL` (https://thescoff.com/).
9. Splits the full archive into `output/data/<year>.json` files consumed by the search page.
10. Copies static assets to `output/`.
11. Source health: any source with no new article for longer than its type's `STALE_DAYS`
    (or `stale_days` in `sources.json`) is listed on `status.html` and written to
    `stale-sources.md`, which CI keeps in sync with a single GitHub issue.

**Backfill** (`backfill.py`): one-off / manual tool to seed the archive with historical
articles from site sitemaps and Wayback Machine snapshots. Not run by CI. `python backfill.py --list`.

**Full-text archive** (`archive.py`, `.github/workflows/archive.yml`): a separate workflow that
saves article text and images to a private repo. Article text must never be committed to this
public repo or served by the site. Usage is in the docstring at the top of `archive.py`.

**Adding a news source**: add an entry to `sources.json` with `name`, `slug`, `feed_url`
(or `scrape_url` / `wp_api_url` for the special cases), and a `type`
(`news`, `blog`, `podcast`, `government`, `institution`, `municipal`). `"paywall": true` puts a
small lock after that source's headlines and "subscription" beside it in the source picker. Place a matching
logo at `static/logos/<slug>.png`. `type` drives grouping in the source picker. On first load, `news` sources
are enabled unless the entry sets `"default": false`; other types are enabled only with `"default": true`.

**Frontend** (`templates/index.html`, `templates/search.html`): self-contained — inline JS
handles dark/light theme toggle (localStorage), visited-link tracking (localStorage, capped
at 500), per-source filtering (collapsible source bar, "icons only" mode), "new since last visit"
marks (localStorage `lastVisit`), a weather strip (open-meteo API, localStorage city list,
cached; places outside the built-in NL list come from open-meteo geocoding when a search has no NL match, stored in localStorage `weatherPlaces`) with Environment Canada warnings for the chosen towns (api.weather.gc.ca), first-visit tips beside the gear and the weather "+" (localStorage `tipSeen:*`), a clock in the viewer's own time zone, auto-refresh on return after 15 min, and service-worker registration.
CSS is in `static/style.css` (newspaper palette, CSS custom properties, `?v=<md5>` cache-bust).
No build tooling or JS bundler.

**Service worker** (`static/sw.js`): network-first for pages, CSS, and article data, with
saved copies used offline; cache-first for images. Third-party requests are not intercepted.

**Search loading** (`templates/search.html`): the newest year loads with the page. Older years
load on the first search, and their matches are appended as each year arrives. A From/To
date filter (one date = that day) works alone or with words. A source bar under the box
lists every source (icons-only mode applies); with words or dates, only those with matches.
Picking a source works alone (all its stories) or narrows the search.
`q`, `from`, `to`, `source` go in the URL.

**Deployment** (`.github/workflows/build.yml`): GitHub Actions builds every 15 min, commits
the updated `data/articles.json` back to `main`, and uploads `output/` as a Pages artifact.
