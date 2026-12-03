#!/usr/bin/env python3
"""Archive the full text and lead image of recent articles into a separate archive directory.

Reads the article list from data/articles.json, so run it after build.py.
For each article not yet archived, it fetches the page, extracts the main text with
trafilatura, downloads the lead image as a downscaled WebP, and appends a record to
<archive>/articles/<YYYY>/<MM>.jsonl (one JSON object per line).

The archive directory is meant to be a separate, private git repo: it holds the full
text of copyrighted articles and must not be published with the site.

Layout of the archive directory:
    articles/2026/12.jsonl        one record per line, by publish month (NL time)
    images/2026/12/<id>.webp      lead images, max 800px wide
    state/failures.json           links that failed, with attempt counts (retried later)

Usage:
    python archive.py --archive-dir ../nlnewsfeed-archive [--days 3] [--limit 150]
"""

import argparse
import glob
import hashlib
import io
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import requests
import trafilatura
from PIL import Image

# Podcasts have no article text worth keeping.
ARCHIVED_TYPES = {"news", "blog", "government", "institution", "municipal"}
MAX_ATTEMPTS = 3
IMAGE_MAX_WIDTH = 800
IMAGE_QUALITY = 70
REQUEST_DELAY = 1.0  # seconds between requests to the same run, to be polite
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; NLNewsFeed-Archiver/1.0)"}


def article_id(link):
    return hashlib.sha1(link.encode()).hexdigest()[:16]


def load_archived_ids(archive_dir):
    ids = set()
    for path in glob.glob(os.path.join(archive_dir, "articles", "*", "*.jsonl")):
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line:
                    ids.add(json.loads(line)["id"])
    return ids


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path) as f:
        return json.load(f)


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write("\n")


def fetch_page(link):
    resp = requests.get(link, timeout=20, headers=HEADERS)
    resp.raise_for_status()
    return resp.text


def extract(html_text, link):
    """Return trafilatura's extraction as a dict, or {} if nothing was found."""
    doc = trafilatura.bare_extraction(
        html_text, url=link, with_metadata=True, include_comments=False,
        include_tables=True, favor_precision=True,
    )
    if doc is None:
        return {}
    return doc.as_dict() if hasattr(doc, "as_dict") else dict(doc)


def save_image(image_url, dest_path):
    """Download an image, downscale it, and save it as WebP. Returns (width, height)."""
    resp = requests.get(image_url, timeout=(5, 20), headers=HEADERS)
    resp.raise_for_status()
    img = Image.open(io.BytesIO(resp.content))
    img = img.convert("RGB")
    if img.width > IMAGE_MAX_WIDTH:
        height = round(img.height * IMAGE_MAX_WIDTH / img.width)
        img = img.resize((IMAGE_MAX_WIDTH, height), Image.LANCZOS)
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    img.save(dest_path, "WEBP", quality=IMAGE_QUALITY, method=6)
    return img.width, img.height


def archive_article(article, archive_dir):
    """Fetch and extract one article. Returns the archive record (raises on fetch failure)."""
    link = article["link"]
    aid = article_id(link)
    published = datetime.fromisoformat(article["published"])
    month_dir = f"{published:%Y}/{published:%m}"

    html_text = fetch_page(link)
    data = extract(html_text, link)
    text = (data.get("text") or "").strip()

    record = {
        "id": aid,
        "link": link,
        "title": article["title"],
        "source_slug": article["source_slug"],
        "source_name": article["source_name"],
        "published": article["published"],
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "status": "ok" if text else "no_text",
        "author": data.get("author"),
        "feed_summary": article.get("summary", ""),
        "description": data.get("description"),
        "tags": data.get("tags") or data.get("categories") or None,
        "text": text,
        "word_count": len(text.split()),
        "image_url": data.get("image"),
        "image_file": None,
    }

    image_url = data.get("image")
    if image_url:
        rel_path = f"images/{month_dir}/{aid}.webp"
        try:
            save_image(image_url, os.path.join(archive_dir, rel_path))
            record["image_file"] = rel_path
        except Exception as e:
            print(f"    image failed: {e}")
    return record


def append_record(record, archive_dir):
    published = datetime.fromisoformat(record["published"])
    path = os.path.join(archive_dir, "articles", f"{published:%Y}", f"{published:%m}.jsonl")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def failed_record(article, error):
    return {
        "id": article_id(article["link"]),
        "link": article["link"],
        "title": article["title"],
        "source_slug": article["source_slug"],
        "source_name": article["source_name"],
        "published": article["published"],
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "status": "failed",
        "error": error,
        "feed_summary": article.get("summary", ""),
        "text": "",
        "word_count": 0,
        "image_url": None,
        "image_file": None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--archive-dir", required=True, help="path to the (private) archive repo")
    parser.add_argument("--cache", default="data/articles.json", help="article list written by build.py")
    parser.add_argument("--sources", default="sources.json")
    parser.add_argument("--days", type=float, default=3, help="only archive articles published in the last N days")
    parser.add_argument("--limit", type=int, default=150, help="max pages to fetch this run")
    args = parser.parse_args()

    sources = {s["slug"]: s for s in json.load(open(args.sources))}
    wanted = {slug for slug, s in sources.items() if s.get("type") in ARCHIVED_TYPES}

    with open(args.cache) as f:
        articles = json.load(f)

    cutoff = datetime.now(timezone.utc) - timedelta(days=args.days)
    archived = load_archived_ids(args.archive_dir)
    failures_path = os.path.join(args.archive_dir, "state", "failures.json")
    failures = load_json(failures_path, {})

    todo = []
    seen = set()
    for a in articles:
        if a["source_slug"] not in wanted or not a["link"].startswith("http"):
            continue
        aid = article_id(a["link"])
        if aid in archived or aid in seen:
            continue
        if datetime.fromisoformat(a["published"]) < cutoff:
            continue
        seen.add(aid)
        todo.append(a)
    todo.sort(key=lambda a: a["published"])
    print(f"{len(archived)} already archived; {len(todo)} to fetch (limit {args.limit}).")

    counts = {"ok": 0, "no_text": 0, "retry": 0, "failed": 0}
    for a in todo[:args.limit]:
        aid = article_id(a["link"])
        print(f"  [{a['source_slug']}] {a['title'][:70]}")
        try:
            record = archive_article(a, args.archive_dir)
        except Exception as e:
            entry = failures.setdefault(aid, {"link": a["link"], "attempts": 0})
            entry["attempts"] += 1
            entry["last_error"] = str(e)[:300]
            print(f"    failed (attempt {entry['attempts']}): {e}")
            if entry["attempts"] >= MAX_ATTEMPTS:
                append_record(failed_record(a, entry["last_error"]), args.archive_dir)
                failures.pop(aid)
                counts["failed"] += 1
            else:
                counts["retry"] += 1
        else:
            append_record(record, args.archive_dir)
            failures.pop(aid, None)
            counts[record["status"]] += 1
        time.sleep(REQUEST_DELAY)

    save_json(failures_path, failures)
    print("Done: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
