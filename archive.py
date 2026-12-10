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

Backfill everything in data/articles.json, keeping the images out of the repo:
    python archive.py --archive-dir ../nlnewsfeed-archive --all --limit 0 \
        --image-dir ~/nlnewsfeed-images

Articles are fetched with one worker per site, so each site still gets one request at
a time with a pause between them. A run that stops can be restarted: it skips
everything already archived.
"""

import argparse
import glob
import hashlib
import io
import json
import os
import sys
import threading
import time
import urllib.parse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import requests
import trafilatura
from PIL import Image

# Podcasts have no article text worth keeping.
ARCHIVED_TYPES = {"news", "blog", "government", "institution", "municipal"}
MAX_ATTEMPTS = 3
IMAGE_MAX_WIDTH = 800
IMAGE_QUALITY = 70
REQUEST_DELAY = 1.0  # seconds between requests to the same site, to be polite
MAX_WORKERS = 16  # sites fetched at the same time
DEAD_IMAGE_HOST_AFTER = 5  # connection failures in a row before a run stops trying a host's images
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


class DeadLink(Exception):
    """The page is gone (404/410): retrying will not help."""


def fetch_page(link):
    resp = requests.get(link, timeout=20, headers=HEADERS)
    if resp.status_code in (404, 410):
        raise DeadLink(f"{resp.status_code} for url: {link}")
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


# Image hosts that fail to connect several times in a row are skipped for the rest of
# the run. Slow downloads don't count, and any success resets the count.
_image_host_failures = defaultdict(int)
_image_host_lock = threading.Lock()


def save_image(image_url, dest_path):
    """Download an image, downscale it, and save it as WebP. Returns (width, height)."""
    host = urllib.parse.urlparse(image_url).netloc
    with _image_host_lock:
        if _image_host_failures[host] >= DEAD_IMAGE_HOST_AFTER:
            raise RuntimeError(f"skipped: {host} is not responding")
    try:
        resp = requests.get(image_url, timeout=(5, 20), headers=HEADERS)
    except requests.ConnectionError:  # includes connect timeouts, not slow reads
        with _image_host_lock:
            _image_host_failures[host] += 1
        raise
    with _image_host_lock:
        _image_host_failures[host] = 0
    resp.raise_for_status()
    img = Image.open(io.BytesIO(resp.content))
    img = img.convert("RGB")
    if img.width > IMAGE_MAX_WIDTH:
        height = round(img.height * IMAGE_MAX_WIDTH / img.width)
        img = img.resize((IMAGE_MAX_WIDTH, height), Image.LANCZOS)
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    img.save(dest_path, "WEBP", quality=IMAGE_QUALITY, method=6)
    return img.width, img.height


def archive_article(article, archive_dir, image_dir=None, images=True):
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
    if image_url and images:
        rel_path = f"images/{month_dir}/{aid}.webp"
        try:
            save_image(image_url, os.path.join(image_dir or archive_dir, rel_path))
            record["image_file"] = rel_path
        except Exception as e:
            print(f"    image failed: {e}")
    return record


_write_lock = threading.Lock()


def append_record(record, archive_dir):
    published = datetime.fromisoformat(record["published"])
    path = os.path.join(archive_dir, "articles", f"{published:%Y}", f"{published:%m}.jsonl")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with _write_lock, open(path, "a") as f:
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


def fill_images(archive_dir, image_dir):
    """Download images for archived records that have an image_url but no saved image.

    Rewrites each month file with the image_file paths filled in.
    """
    image_dir = image_dir or archive_dir
    files = sorted(glob.glob(os.path.join(archive_dir, "articles", "*", "*.jsonl")))
    by_host = defaultdict(list)
    for path in files:
        with open(path) as f:
            for i, line in enumerate(f):
                r = json.loads(line)
                if r.get("status") != "ok" or not r.get("image_url"):
                    continue
                if r.get("image_file") and os.path.exists(os.path.join(image_dir, r["image_file"])):
                    continue
                by_host[urllib.parse.urlparse(r["image_url"]).netloc].append((path, i, r))
    total = sum(len(v) for v in by_host.values())
    print(f"{total} images to fetch from {len(by_host)} hosts.")

    found = {}  # (path, line number) -> image_file
    lock = threading.Lock()
    done = [0, 0]

    def work(items):
        for path, i, r in items:
            published = datetime.fromisoformat(r["published"])
            rel_path = f"images/{published:%Y}/{published:%m}/{r['id']}.webp"
            try:
                save_image(r["image_url"], os.path.join(image_dir, rel_path))
                ok = True
            except Exception:
                ok = False
            with lock:
                done[0] += 1
                if ok:
                    found[(path, i)] = rel_path
                    done[1] += 1
                if done[0] % 500 == 0:
                    print(f"  {done[0]}/{total} tried, {done[1]} saved", flush=True)
            time.sleep(REQUEST_DELAY / 2)

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        for items in sorted(by_host.values(), key=len, reverse=True):
            pool.submit(work, items)

    for path in files:
        with open(path) as f:
            lines = f.readlines()
        changed = False
        for i, line in enumerate(lines):
            if (path, i) in found:
                r = json.loads(line)
                r["image_file"] = found[(path, i)]
                lines[i] = json.dumps(r, ensure_ascii=False) + "\n"
                changed = True
        if changed:
            tmp = path + ".tmp"
            with open(tmp, "w") as f:
                f.writelines(lines)
            os.replace(tmp, path)
    print(f"Done: saved {done[1]} of {total} images.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--archive-dir", required=True, help="path to the (private) archive repo")
    parser.add_argument("--cache", default="data/articles.json", help="article list written by build.py")
    parser.add_argument("--sources", default="sources.json")
    parser.add_argument("--days", type=float, default=3, help="only archive articles published in the last N days")
    parser.add_argument("--all", action="store_true", help="archive every article, however old (overrides --days)")
    parser.add_argument("--limit", type=int, default=150, help="max pages to fetch this run (0 = no limit)")
    parser.add_argument("--image-dir", help="save images here instead of in the archive dir")
    parser.add_argument("--no-images", action="store_true", help="skip images (image_url is still recorded)")
    parser.add_argument("--fill-images", action="store_true",
                        help="only download missing images for articles already archived, then exit")
    args = parser.parse_args()

    if args.fill_images:
        fill_images(args.archive_dir, args.image_dir)
        return 0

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
        if not args.all and datetime.fromisoformat(a["published"]) < cutoff:
            continue
        seen.add(aid)
        todo.append(a)
    todo.sort(key=lambda a: a["published"])
    if args.limit:
        todo = todo[:args.limit]
    print(f"{len(archived)} already archived; {len(todo)} to fetch.")

    # One queue per site, so each site gets one request at a time.
    by_site = defaultdict(list)
    for a in todo:
        by_site[urllib.parse.urlparse(a["link"]).netloc].append(a)

    counts = {"ok": 0, "no_text": 0, "retry": 0, "failed": 0}
    lock = threading.Lock()
    started = time.time()

    def finish(a, status, message):
        with lock:
            counts[status] += 1
            done = sum(counts.values())
            print(f"  {done}/{len(todo)} [{a['source_slug']}] {a['title'][:60]}{message}", flush=True)
            if done % 200 == 0:
                save_json(failures_path, failures)
                rate = done / (time.time() - started)
                left = (len(todo) - done) / rate / 60 if rate else 0
                print(f"  -- {counts} | about {left:.0f} min left", flush=True)

    def work(site_articles):
        for a in site_articles:
            aid = article_id(a["link"])
            try:
                record = archive_article(a, args.archive_dir, args.image_dir, images=not args.no_images)
            except Exception as e:
                with lock:
                    entry = failures.setdefault(aid, {"link": a["link"], "attempts": 0})
                    entry["attempts"] += 1
                    entry["last_error"] = str(e)[:300]
                    give_up = isinstance(e, DeadLink) or entry["attempts"] >= MAX_ATTEMPTS
                    if give_up:
                        failures.pop(aid)
                if give_up:
                    append_record(failed_record(a, entry["last_error"]), args.archive_dir)
                    finish(a, "failed", f" -- failed: {e}")
                else:
                    finish(a, "retry", f" -- will retry (attempt {entry['attempts']}): {e}")
            else:
                append_record(record, args.archive_dir)
                with lock:
                    failures.pop(aid, None)
                finish(a, record["status"], "")
            time.sleep(REQUEST_DELAY)

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        # Biggest sites first, so they don't all end up waiting at the end.
        for site_articles in sorted(by_site.values(), key=len, reverse=True):
            pool.submit(work, site_articles)

    save_json(failures_path, failures)
    print("Done: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
