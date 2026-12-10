# Data Flow: From Outlet to Browser

This document traces how a news article travels from an outlet's website to the page.

---

## Step 1: Sources

Every outlet is one entry in `sources.json`:

```json
{ "name": "CBC", "slug": "cbc", "feed_url": "https://www.cbc.ca/webfeed/rss/rss-canada-newfoundland", "type": "news" }
```

- `slug`: a short id, used in the HTML and for the logo file (`static/logos/cbc.png`)
- `type`: `news`, `blog`, `podcast`, `government`, `institution` or `municipal`; groups the sources in the picker
- `default`: optional; `true` or `false` overrides whether the source is on for new visitors

Most outlets publish an **RSS feed**, an XML format made for programs like this one:

```xml
<rss>
  <channel>
    <item>
      <title>Premier announces new ferry route</title>
      <link>https://www.cbc.ca/news/...</link>
      <pubDate>Sat, 15 Mar 2026 18:16:42 GMT</pubDate>
      <description>The provincial government announced...</description>
    </item>
    <!-- more items... -->
  </channel>
</rss>
```

Feeds hold only the latest 10 to 30 articles. Once an article drops off, it's gone, which is why the site keeps its own archive.

Not every outlet has a working feed, so there are two other kinds of source:
- **`wp_api_url`**: sites built on WordPress can return their posts as JSON (The Telegram)
- **`scrape_url`**: no feed at all, so `build.py` reads the page's HTML with BeautifulSoup (GovNL news releases)

---

## Step 2: Fetching and parsing (Python)

`build.py` fetches all sources at the same time, eight at once, so one slow site doesn't hold up the rest. For an RSS source it uses `requests` to download the feed and `feedparser` to read the XML:

```python
resp = requests.get(source["feed_url"], timeout=15, headers={"User-Agent": USER_AGENT})
feed = feedparser.parse(resp.content)

for entry in feed.entries:
    # entry.title, entry.link, entry.published, entry.summary
```

Whatever the kind of source, each article ends up in the same shape:

```python
{
    "title": "Premier announces new ferry route",
    "link": "https://www.cbc.ca/news/...",
    "published": datetime(2026, 3, 15, 15, 46, 42, tzinfo=NL_TZ),
    "source_name": "CBC",
    "source_slug": "cbc",
    "summary": "The provincial government announced..."
}
```

The `published` time is converted to Newfoundland time (NST or NDT) by `to_nl_time()`.

If a source fails, the error is recorded and the build carries on with the others. A source that has gone quiet for too long shows up on the status page and in a GitHub issue.

---

## Step 3: Archive merge

Fresh articles are merged into the archive (`data/articles.json`):

```
Archive (35,000 articles)
         +
Fresh articles (300, almost all already in the archive)
         =
Archive (35,012 articles; only 12 were new)
```

Two articles count as the same story if:
- they have the same link (after removing tracking bits like `?utm_source=`), or
- a news outlet posted the same title and summary again under a new link within 3 days

When a story is seen again, it keeps its original time but takes the newest headline. A headline edited to "UPDATE: ..." replaces the old one instead of appearing twice.

---

## Step 4: Saving

Before saving, Python's datetime objects become ISO 8601 strings:

```
Python datetime:  datetime(2026, 3, 15, 15, 46, 42, tzinfo=NL_TZ)
JSON string:      "2026-03-15T15:46:42-02:30"
```

`-02:30` is Newfoundland Daylight Time (NDT). In winter it's `-03:30` (NST). Keeping the offset means the exact moment can be rebuilt later.

GitHub Actions then commits the updated `data/articles.json` back to the repository, so the next build starts from it.

---

## Step 5: Template rendering

`build.py` keeps the last 7 days and groups them by date:

```python
today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
cutoff = today_start - timedelta(days=6)
recent = sorted((a for a in articles if a["published"] >= cutoff),
                key=lambda a: a["published"], reverse=True)
articles_by_date = [(label, list(group)) for label, group in
                    groupby(recent, key=lambda a: a["published"].strftime("%A, %B %-d"))]
```

The template (`templates/index.html`) loops over the dates, then the articles in each:

```html
{% for date_label, group in articles_by_date %}
<h2 class="date-header">{{ date_label }}</h2>
{% for article in group %}
<article class="article-row" data-source="{{ article.source_slug }}">
  <time class="article-time" datetime="{{ article.published.isoformat() }}">
    {{ article.published.strftime('%I:%M%p').lstrip('0').lower() }}
  </time>
  <img class="source-logo" src="logos/{{ article.source_slug }}.png" alt="{{ article.source_name }}">
  <span class="article-title"><a href="{{ article.link }}">{{ article.title }}</a></span>
</article>
{% endfor %}
{% endfor %}
```

**Jinja2 syntax:**
- `{% for ... %}`: a loop
- `{{ ... }}`: print a value
- `.strftime()`: Python date formatting (`%A, %B %-d` gives "Sunday, March 15"; `%I:%M%p` gives "03:46PM", which becomes "3:46pm")

The output is plain HTML: no JavaScript is needed to show the articles.

---

## Step 6: Search files

The search page can't use the HTML, because that only has 7 days. `build.py` also splits the whole archive into one file per year:

```
output/data/years.json    [{"year": 2026, "count": 18858}, {"year": 2025, "count": 6387}, ...]
output/data/2026.json     every 2026 article
output/data/2025.json     every 2025 article
...
```

The search page loads the newest year right away, and older years only when someone searches.

---

## Step 7: In the browser

When a reader opens the page, the HTML is already complete. JavaScript then adds the personal touches:

```
HTML arrives (all articles from the past week)
  |
  v
JS reads localStorage for preferences
  |
  v
Applies the theme (dark/light)
Marks visited links
Hides sources the reader has turned off
Loads the weather for their towns
  |
  v
Reader sees their own view
```

The `data-source` attribute on each `<article>` is what the filtering uses:

```js
articles.forEach(function(article) {
  var src = article.getAttribute('data-source');
  article.style.display = isEnabled(src) ? '' : 'none';
});
```

---

## The full journey

```
CBC publishes an article
        |
        v
CBC's RSS feed updates
        |
        v  (every 15 min)
build.py fetches the feed
        |
        v
Converted to a Python dict, time in NL time
        |
        v
Merged into data/articles.json (duplicates collapsed)
        |
        v
Last 7 days rendered to HTML; whole archive split into yearly JSON
        |
        v
Deployed to GitHub Pages
        |
        v  (reader visits)
Browser loads the HTML (articles already in the page)
        |
        v
JavaScript adds filtering, themes, weather and visited tracking
```
