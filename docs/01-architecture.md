# Architecture Overview

"the scoff" (a good feed of NL news) is a **static site**: no server runs when someone visits it. A Python script runs every 15 minutes, fetches news from Newfoundland and Labrador outlets, generates plain HTML, and publishes it to GitHub Pages.

## How the pieces fit together

```
sources.json          List of outlets and where to fetch each one
     |
     v
build.py              Python script that:
     |                  1. Loads sources.json
     |                  2. Fetches every source (RSS, WordPress API, or a scraped page)
     |                  3. Merges new articles into data/articles.json (the archive)
     |                  4. Renders the last 7 days into HTML using templates
     |                  5. Splits the archive into one JSON file per year for search
     |
     v
templates/            Jinja2 templates: HTML structure + inline JavaScript
  index.html           The news feed
  search.html          Archive search
  status.html          Source health (when each outlet last published)
static/               Copied into the site as-is
  style.css            All styling (CSS custom properties, dark mode, responsive)
  sw.js                Service worker for offline support (PWA)
  manifest.json        PWA manifest (app name, icons)
  logos/, icons/       Outlet logos and app icons
     |
     v
output/               The finished site (uploaded to GitHub Pages)
  index.html, search.html, status.html
  style.css, sw.js, manifest.json, logos/, icons/
  data/years.json      List of years in the archive
  data/2026.json ...   One file of articles per year, loaded by the search page
```

## Key concept: static site generation

In a traditional web app, a server builds each page when it is requested. This site is **pre-built**: the Python script runs *before* anyone visits. By the time someone opens the page, the articles are already in the HTML, with no database and no server-side code.

This is the same approach used by tools like Jekyll, Hugo, and Eleventy.

The page still calls a few outside services from the browser: the weather (open-meteo.com), weather warnings (Environment Canada), and the yearly article files on the search page.

## The build cycle

This runs automatically with GitHub Actions (`.github/workflows/build.yml`):

1. **Check out** the repository
2. **Install** the Python packages in `requirements.txt` (`requests`, `feedparser`, `beautifulsoup4`, `jinja2`)
3. **Run** `python build.py`
4. **Commit** the updated archive (`data/articles.json`) back to the repo
5. **Open or close an issue** if a source has stopped publishing
6. **Deploy** the `output/` folder to GitHub Pages

The schedule `7,22,37,52 * * * *` means "at 7, 22, 37 and 52 minutes past every hour". That's every 15 minutes, avoiding the round minutes when GitHub's scheduler is busiest.

## File-by-file summary

| File | Language | Purpose |
|------|----------|---------|
| `sources.json` | JSON | Which outlets to fetch, and how |
| `build.py` | Python | Fetches sources, manages the archive, generates the site |
| `data/articles.json` | JSON | Archive of every article ever fetched |
| `templates/index.html` | HTML + Jinja2 + JS | The feed page and its JavaScript |
| `templates/search.html` | HTML + Jinja2 + JS | The archive search page |
| `templates/status.html` | HTML + Jinja2 | Source health page |
| `static/style.css` | CSS | All visual styling |
| `static/sw.js` | JavaScript | Service worker for offline/PWA support |
| `static/manifest.json` | JSON | PWA configuration (app name, icons) |
| `backfill.py` | Python | One-off tool to add older articles to the archive |
| `.github/workflows/build.yml` | YAML | GitHub Actions automation |

## What runs where

| Code | Runs on... | When |
|------|-----------|------|
| `build.py` | GitHub's servers (Actions) | Every 15 minutes |
| Jinja2 parts of the templates | GitHub's servers (during the build) | Every 15 minutes |
| Inline `<script>` in the pages | The reader's browser | Every page visit |
| `sw.js` | The reader's browser (background) | After the first visit |
| `style.css` | The reader's browser | Every page visit |
