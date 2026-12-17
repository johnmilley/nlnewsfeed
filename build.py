#!/usr/bin/env python3
"""Fetch RSS feeds from NL news sources and generate a static HTML page."""

import calendar
import hashlib
import html
import json
import os
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime, parsedate_to_datetime
from itertools import groupby
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from xml.sax.saxutils import escape as xml_escape
from zoneinfo import ZoneInfo

import feedparser
import requests
from bs4 import BeautifulSoup
from jinja2 import Environment, FileSystemLoader

NL_TZ = ZoneInfo("America/St_Johns")
USER_AGENT = "NLNewsFeed/1.0"  # CBC rejects longer UAs with a URL in them
CACHE_PATH = "data/articles.json"
HEALTH_REPORT_PATH = "stale-sources.md"
SITE_URL = "https://thescoff.com/"
FEED_SIZE = 100
# Web3Forms access key for the "add an outlet" form, which relays it by email. The key
# only sends mail to its owner, so it's safe in the page; it comes from a GitHub repo
# variable so it can change without a commit. Unset, the page links to the GitHub
# issue form instead.
WEB3FORMS_KEY = os.environ.get("WEB3FORMS_KEY", "").strip()

# Cloudflare Web Analytics site token, from a GitHub repo variable. It is public
# (it sits in every page). Unset, pages carry no analytics.
CF_ANALYTICS_TOKEN = os.environ.get("CF_ANALYTICS_TOKEN", "").strip().lower()
if not re.fullmatch(r"[0-9a-f]{32}", CF_ANALYTICS_TOKEN):
    CF_ANALYTICS_TOKEN = ""

# Days without a new article before a source is reported as stale.
# Override per source with "stale_days" in sources.json.
STALE_DAYS = {
    "news": 7,
    "government": 10,
    "blog": 45,
    "podcast": 45,
    "institution": 30,
    "municipal": 30,
}

# Same-source articles with the same title and summary published this close
# together are treated as one story (e.g. NTV reposting under a "-2" URL).
REPOST_WINDOW = timedelta(hours=72)

TRACKING_PARAMS = {"cmp", "fbclid", "gclid", "rss", "ref"}


def load_sources(path="sources.json"):
    with open(path) as f:
        return json.load(f)


def to_nl_time(dt):
    """Convert a datetime to Newfoundland time (NST/NDT)."""
    return dt.astimezone(NL_TZ)


def clean_link(link):
    """Only allow http(s) links through; anything else becomes '#'."""
    link = (link or "").strip()
    return link if link.startswith(("http://", "https://")) else "#"


def normalize_link(link):
    """Canonical form of a URL for dedup: no tracking params, fragment or trailing slash."""
    parts = urlsplit(link)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if k.lower() not in TRACKING_PARAMS and not k.lower().startswith("utm_")]
    path = parts.path.rstrip("/") or "/"
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return urlunsplit(("https", host, path, urlencode(query), ""))


def clean_summary(text):
    text = html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()
    # Some feeds put only a "Continue reading" link in the description
    if re.fullmatch(r"(continue reading|read more)\W*", text, re.I):
        return ""
    return text[:200].rsplit(" ", 1)[0] if len(text) > 200 else text


def _fetch_release_time(url):
    """Fetch the datePublished from a single gov.nl.ca release page."""
    try:
        resp = requests.get(url, timeout=10, headers={"User-Agent": USER_AGENT})
        resp.raise_for_status()
        match = re.search(r'"datePublished"\s*:\s*"([^"]+)"', resp.text)
        if match:
            return datetime.fromisoformat(match.group(1))
    except Exception:
        pass
    return None


def scrape_gov_releases(source, cached_links):
    """Scrape government news releases from gov.nl.ca. Skip already-cached links."""
    articles = []
    resp = requests.get(source["scrape_url"], timeout=15, headers={"User-Agent": USER_AGENT})
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    current_date = None
    for el in soup.select(".entry-content h2, .entry-content ul li"):
        if el.name == "h2":
            current_date = el.get_text(strip=True)
            continue
        if current_date is None:
            continue
        a_tag = el.select_one("span.title a")
        dept_span = el.select_one("span.department")
        if not a_tag:
            continue
        link = a_tag.get("href", "")
        if not link.startswith("http"):
            link = "https://www.gov.nl.ca" + link
        if normalize_link(link) in cached_links:
            continue

        # Fetch actual publish time from individual release page
        pub = _fetch_release_time(link)
        if pub is None:
            year_match = re.search(r"/releases/(\d{4})/", link)
            year = int(year_match.group(1)) if year_match else datetime.now(NL_TZ).year
            try:
                pub = datetime.strptime(f"{current_date} {year}", "%B %d %Y")
                pub = pub.replace(hour=12, tzinfo=NL_TZ)
            except ValueError:
                pub = datetime.now(timezone.utc)
        if pub.tzinfo is None:
            pub = pub.replace(tzinfo=timezone.utc)

        department = dept_span.get_text(strip=True) if dept_span else ""
        articles.append({
            "title": a_tag.get_text(strip=True),
            "link": clean_link(link),
            "published": to_nl_time(pub),
            "source_name": source["name"],
            "source_slug": source["slug"],
            "summary": department,
        })
    return articles


def fetch_wp_posts(source):
    """Fetch posts from a WordPress REST API (for sites that have turned off RSS)."""
    resp = requests.get(source["wp_api_url"], timeout=15, headers={"User-Agent": USER_AGENT},
                        params={"_fields": "date_gmt,link,title,excerpt"})
    resp.raise_for_status()
    return [{
        "title": html.unescape(post["title"]["rendered"]).strip(),
        "link": clean_link(post.get("link")),
        "published": to_nl_time(datetime.fromisoformat(post["date_gmt"]).replace(tzinfo=timezone.utc)),
        "source_name": source["name"],
        "source_slug": source["slug"],
        "summary": clean_summary(post.get("excerpt", {}).get("rendered", "")),
    } for post in resp.json()]


def _entry_published(entry):
    """Best-effort publish time for a feed entry, or None if it has none."""
    # feedparser normalizes RSS and Atom/ISO dates into UTC struct_time
    for key in ("published_parsed", "updated_parsed"):
        parsed = entry.get(key)
        if parsed:
            return datetime.fromtimestamp(calendar.timegm(parsed), timezone.utc)
    for key in ("published", "updated"):
        if entry.get(key):
            try:
                dt = parsedate_to_datetime(entry[key])
                return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
            except Exception:
                pass
            try:
                # e.g. "Tue, 08 December 2026 18:50:00": full month name, no zone (UTC)
                dt = datetime.strptime(entry[key].strip(), "%a, %d %B %Y %H:%M:%S")
                return dt.replace(tzinfo=timezone.utc)
            except ValueError:
                pass
    return None


def fetch_rss(source):
    resp = requests.get(source["feed_url"], timeout=15, headers={"User-Agent": USER_AGENT})
    resp.raise_for_status()
    feed = feedparser.parse(resp.content)
    if not feed.entries and feed.bozo:
        raise ValueError(f"unparseable feed: {feed.bozo_exception}")

    articles = []
    for entry in feed.entries:
        # WordPress lists password-protected posts that readers can't open.
        if entry.get("title", "").startswith("Protected:"):
            continue

        # Undated entries get "now"; merge_articles keeps the first-seen time,
        # so they don't jump to the top on every build.
        published = _entry_published(entry) or datetime.now(timezone.utc)

        link = entry.get("link", "")
        if not link or not link.startswith("http"):
            # Podcast feeds often lack <link>; use enclosure URL instead
            enclosures = entry.get("enclosures", [])
            link = enclosures[0].get("href", "#") if enclosures else "#"
        # If link points to a media file, use source_url as a landing page
        if link.endswith((".mp3", ".m4a", ".wav")) and source.get("source_url"):
            link = source["source_url"]

        articles.append({
            "title": entry.get("title", "").strip(),
            "link": clean_link(link),
            "published": to_nl_time(published),
            "source_name": source["name"],
            "source_slug": source["slug"],
            "summary": clean_summary(entry.get("summary", entry.get("description", ""))),
        })
    return articles


def fetch_source(source, cached_links):
    """Fetch one source. Returns (articles, error message or None)."""
    try:
        if source.get("scrape_url"):
            return scrape_gov_releases(source, cached_links), None
        if source.get("wp_api_url"):
            return fetch_wp_posts(source), None
        if source.get("feed_url"):
            return fetch_rss(source), None
        return [], "no feed_url, scrape_url or wp_api_url"
    except Exception as e:
        return [], f"{type(e).__name__}: {e}"


def fetch_articles(sources, cached_links=None):
    """Fetch all sources in parallel. Returns (articles, {slug: error})."""
    cached_links = cached_links or set()
    articles, errors = [], {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = pool.map(lambda s: fetch_source(s, cached_links), sources)
        for source, (items, error) in zip(sources, results):
            if error:
                print(f"  {source['name']}: ERROR {error}")
                errors[source["slug"]] = error
            else:
                print(f"  {source['name']}: {len(items)} items")
            articles.extend(items)
    articles.sort(key=lambda a: a["published"], reverse=True)
    return articles, errors


def load_cache():
    """Load the article cache from disk."""
    if not os.path.exists(CACHE_PATH):
        return []
    with open(CACHE_PATH) as f:
        return json.load(f)


def save_cache(articles):
    """Save the article cache to disk."""
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    with open(CACHE_PATH, "w") as f:
        json.dump(articles, f, indent=2, default=str)
    print(f"Saved {len(articles)} articles to cache.")


def _link_key(article, shared_links):
    """Dedup key by normalized URL.

    Articles without a link of their own (podcast episodes that all point to
    one landing page) fall back to exact source + title + publish time.
    """
    link = article["link"]
    if link == "#" or link in shared_links:
        return (article["source_slug"], article["title"], article["published"].isoformat())
    return (article["source_slug"], normalize_link(link))


def _repost_key(article, news_slugs):
    """Same source, title and summary: a repost of the same story under a new URL.

    Only applies to news outlets. Municipal and government sources repeat
    notices word for word ("Flushing Notice", "Environmental Assessment
    Bulletin") for genuinely separate events.
    """
    if not article["summary"] or article["source_slug"] not in news_slugs:
        return None
    norm = lambda text: re.sub(r"\W+", " ", text.lower()).strip()
    return (article["source_slug"], norm(article["title"]), norm(article["summary"]))


def merge_articles(cached, fresh, sources):
    """Merge fresh articles into the archive, collapsing duplicates.

    Two articles are the same story when they share a normalized link, or a
    news source, title and summary within REPOST_WINDOW. Links shared by many episodes
    (podcast landing pages) match on title and exact time instead. The first-seen publish
    time is kept; the most recently seen title and summary win, so headline
    edits ("UPDATE: ...") replace the old headline instead of duplicating it.
    The cached archive runs through the same pass, cleaning up older duplicates.
    Items with a blank headline (e.g. VOCM's syndicated weather alerts) are dropped.
    """
    shared_links = {s["source_url"] for s in sources if s.get("source_url")}
    news_slugs = {s["slug"] for s in sources if s.get("type", "news") == "news"}
    merged = []
    by_link = {}
    by_repost = {}
    new_count = collapsed = 0

    for is_fresh, article in [(False, a) for a in cached] + [(True, a) for a in fresh]:
        if not article["title"].strip():
            continue
        lkey = _link_key(article, shared_links)
        rkey = _repost_key(article, news_slugs)
        match = by_link.get(lkey)
        if match is None and rkey:
            for other in by_repost.get(rkey, ()):
                if abs(other["published"] - article["published"]) <= REPOST_WINDOW:
                    match = other
                    break
        if match is not None:
            if not is_fresh:
                collapsed += 1
            if article["title"] != match["title"] or article["summary"] != match["summary"]:
                match["title"] = article["title"]
                match["summary"] = article["summary"] or match["summary"]
            by_link.setdefault(lkey, match)
            continue
        merged.append(article)
        by_link[lkey] = article
        if rkey:
            by_repost.setdefault(rkey, []).append(article)
        if is_fresh:
            new_count += 1

    if collapsed:
        print(f"Collapsed {collapsed} duplicate articles already in the archive.")
    print(f"Merged {new_count} new articles ({len(merged)} total).")
    return merged


def serialize_articles(articles):
    """Convert articles to JSON-serializable format."""
    return [{
        "title": a["title"],
        "link": a["link"],
        "published": a["published"].isoformat(),
        "source_name": a["source_name"],
        "source_slug": a["source_slug"],
        "summary": a["summary"],
    } for a in articles]


def deserialize_articles(raw):
    """Convert cached JSON articles back to usable dicts with datetime objects."""
    articles = []
    for a in raw:
        pub = a["published"]
        if isinstance(pub, str):
            pub = datetime.fromisoformat(pub)
        articles.append({
            "title": a["title"],
            "link": clean_link(a["link"]),
            "published": to_nl_time(pub),
            "source_name": a["source_name"],
            "source_slug": a["source_slug"],
            "summary": a.get("summary", ""),
        })
    return articles


def source_health(articles, sources, errors, now):
    """Per-source status: newest article, fetch error, and whether it looks stale."""
    newest = {}
    for a in articles:
        slug = a["source_slug"]
        if slug not in newest or a["published"] > newest[slug]:
            newest[slug] = a["published"]

    health = []
    for s in sources:
        limit = s.get("stale_days", STALE_DAYS.get(s.get("type", "news"), 14))
        last = newest.get(s["slug"])
        age_days = (now - last).days if last else None
        health.append({
            "name": s["name"],
            "slug": s["slug"],
            "type": s.get("type", "news"),
            "newest": last,
            "age_days": age_days,
            "stale_days": limit,
            "stale": age_days is None or age_days > limit,
            "error": errors.get(s["slug"]),
        })
    return health


def write_health_report(health):
    """Write a markdown report of stale sources for CI to turn into an issue.

    The file only exists when at least one source is stale.
    """
    stale = [h for h in health if h["stale"]]
    if os.path.exists(HEALTH_REPORT_PATH):
        os.remove(HEALTH_REPORT_PATH)
    if not stale:
        print("All sources healthy.")
        return
    lines = [
        "These sources have had no new articles for longer than expected.",
        "",
        "| Source | Newest article | Threshold | Current fetch |",
        "|---|---|---|---|",
    ]
    for h in stale:
        newest = f"{h['newest']:%Y-%m-%d} ({h['age_days']} days ago)" if h["newest"] else "never"
        fetch = f"`{h['error']}`" if h["error"] else "OK (no new items)"
        lines.append(f"| {h['name']} (`{h['slug']}`) | {newest} | {h['stale_days']} days | {fetch} |")
    lines += ["", "This issue is updated automatically and closes when all sources recover."]
    with open(HEALTH_REPORT_PATH, "w") as f:
        f.write("\n".join(lines) + "\n")
    print(f"STALE: {', '.join(h['slug'] for h in stale)}")


def write_feed(articles, now, path="output/feed.xml"):
    """RSS 2.0 feed of the newest articles: headline, link, source and time only.
    Summaries are left out: the feed points to the outlets, it doesn't republish them."""
    newest = sorted((a for a in articles if a["link"] != "#"),
                    key=lambda a: a["published"], reverse=True)[:FEED_SIZE]
    items = []
    for a in newest:
        link = xml_escape(a["link"])
        source = xml_escape(a["source_name"])
        items.append(
            "    <item>\n"
            f"      <title>{xml_escape(a['title'])}</title>\n"
            f"      <link>{link}</link>\n"
            f"      <guid isPermaLink=\"true\">{link}</guid>\n"
            f"      <pubDate>{format_datetime(a['published'])}</pubDate>\n"
            f"      <dc:creator>{source}</dc:creator>\n"
            f"      <category>{source}</category>\n"
            "    </item>\n")
    with open(path, "w") as f:
        f.write(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
            "  <channel>\n"
            "    <title>the scoff - a good feed of NL news</title>\n"
            f"    <link>{SITE_URL}</link>\n"
            f'    <atom:link href="{SITE_URL}feed.xml" rel="self" type="application/rss+xml"/>\n'
            "    <description>The latest Newfoundland &amp; Labrador news from local outlets.</description>\n"
            "    <language>en-ca</language>\n"
            f"    <lastBuildDate>{format_datetime(now)}</lastBuildDate>\n"
            "    <ttl>15</ttl>\n"
            + "".join(items) +
            "  </channel>\n</rss>\n")


def build_site(articles, sources, health):
    env = Environment(loader=FileSystemLoader("templates"), autoescape=True)
    now = to_nl_time(datetime.now(timezone.utc))

    # Cache-busting hash from CSS file content
    with open("static/style.css", "rb") as f:
        css_hash = hashlib.md5(f.read()).hexdigest()[:8]

    # Only show last 7 calendar days on the main page (today + 6 previous days)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    cutoff = today_start - timedelta(days=6)
    recent = sorted((a for a in articles if a["published"] >= cutoff),
                    key=lambda a: a["published"], reverse=True)
    articles_by_date = [(label, list(group)) for label, group in
                        groupby(recent, key=lambda a: a["published"].strftime("%A, %B %-d"))]

    paywalled = {s["slug"] for s in sources if s.get("paywall")}
    context = {"sources": sources, "paywalled": paywalled, "css_hash": css_hash, "cf_analytics_token": CF_ANALYTICS_TOKEN}

    os.makedirs("output", exist_ok=True)
    pages = {
        "index.html": env.get_template("index.html").render(
            articles_by_date=articles_by_date, updated=now,
            today_label=now.strftime("%A, %B %-d"), **context),
        "search.html": env.get_template("search.html").render(**context),
        "status.html": env.get_template("status.html").render(health=health, updated=now, **context),
        "request.html": env.get_template("request.html").render(form_key=WEB3FORMS_KEY, **context),
    }
    for name, page in pages.items():
        with open(f"output/{name}", "w") as f:
            f.write(page)
    write_feed(articles, now)

    # Split archive into per-year JSON files for search page
    # Clean out stale data files first
    data_dir = "output/data"
    if os.path.exists(data_dir):
        shutil.rmtree(data_dir)
    os.makedirs(data_dir)
    by_year = {}
    for a in articles:
        by_year.setdefault(a["published"].year, []).append(a)

    years_index = []
    for y in sorted(by_year, reverse=True):
        year_articles = serialize_articles(by_year[y])
        with open(f"output/data/{y}.json", "w") as f:
            json.dump(year_articles, f, separators=(",", ":"))
        years_index.append({"year": y, "count": len(year_articles)})

    with open("output/data/years.json", "w") as f:
        json.dump(years_index, f)
    print(f"Split archive into {len(years_index)} year files: {', '.join(str(y['year']) for y in years_index)}")

    shutil.copy("static/style.css", "output/style.css")
    shutil.copy("static/manifest.json", "output/manifest.json")
    shutil.copy("static/sw.js", "output/sw.js")
    shutil.copytree("static/logos", "output/logos", dirs_exist_ok=True)
    shutil.copytree("static/icons", "output/icons", dirs_exist_ok=True)
    print(f"Built output/index.html with {len(recent)} articles (7-day view).")


def main():
    sources = load_sources()

    cached = deserialize_articles(load_cache())

    # Pass cached links so scrapers skip releases they already have
    cached_links = {normalize_link(a["link"]) for a in cached if a["link"] != "#"}
    print(f"Fetching {len(sources)} sources...")
    fresh, errors = fetch_articles(sources, cached_links)

    all_articles = merge_articles(cached, fresh, sources)
    save_cache(serialize_articles(all_articles))

    now = to_nl_time(datetime.now(timezone.utc))
    health = source_health(all_articles, sources, errors, now)
    build_site(all_articles, sources, health)
    write_health_report(health)


if __name__ == "__main__":
    main()
