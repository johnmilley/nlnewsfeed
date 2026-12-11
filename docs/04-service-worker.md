# Service Worker & PWA

The file `static/sw.js` is a **service worker**: a JavaScript file that runs in the background, separate from the web page. It sits between the page and the network, and can answer requests from saved copies. That's what makes the site work offline.

Together with `static/manifest.json`, this makes the site a **Progressive Web App (PWA)**: readers can "install" it to their home screen and use it like an app.

---

## How the service worker is registered

In `templates/index.html`:

```js
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('sw.js');
}
```

The `if` check means it only runs in browsers that support service workers. The path is relative (`sw.js`, not `/sw.js`) so the site works in a subfolder too: it ran at `johnmilley.github.io/nlnewsfeed/` before moving to `thescoff.com`, and that address now redirects.

---

## The three lifecycle events

### 1. `install`: first-time setup

```js
var CACHE = 'goodfeed-v3';
var PRECACHE = ['./', 'search.html', 'style.css', 'manifest.json'];

self.addEventListener('install', function(e) {
  e.waitUntil(
    caches.open(CACHE).then(function(cache) {
      return cache.addAll(PRECACHE);
    })
  );
  self.skipWaiting();
});
```

- Opens a named cache (`'goodfeed-v3'`)
- Downloads and saves the main pages and the stylesheet
- `self.skipWaiting()` starts using the new version right away instead of waiting for every tab to close

**`e.waitUntil()`** tells the browser "don't finish installing until this is done". Without it, installation could finish before the files were saved.

### 2. `activate`: clean up old caches

```js
self.addEventListener('activate', function(e) {
  e.waitUntil(
    caches.keys().then(function(keys) {
      return Promise.all(
        keys.filter(function(k) { return k !== CACHE; })
            .map(function(k) { return caches.delete(k); })
      );
    })
  );
  self.clients.claim();
});
```

When the cache name changes (say from `'goodfeed-v2'` to `'goodfeed-v3'`), this deletes the old caches. `self.clients.claim()` lets the new service worker take over open tabs immediately.

**Concepts:** `Promise.all()` waits for several async jobs at once. `.filter()` and `.map()` are chained: first keep only the old caches, then turn each into a delete.

### 3. `fetch`: answering requests

```js
self.addEventListener('fetch', function(e) {
  var url = new URL(e.request.url);

  // Leave other websites (such as the weather API) to the browser.
  if (e.request.method !== 'GET' || url.origin !== self.location.origin) return;

  if (e.request.destination === 'image' || e.request.destination === 'font') {
    // Logos and icons rarely change: use the saved copy first.
    e.respondWith(
      caches.match(e.request).then(function(cached) {
        return cached || fetch(e.request).then(function(resp) {
          saveResponse(e, e.request, resp);
          return resp;
        });
      })
    );
    return;
  }

  // Pages, styles and article data: try the network, fall back to the saved copy.
  var key = url.origin + url.pathname;
  e.respondWith(
    fetch(e.request).then(function(resp) {
      saveResponse(e, key, resp);
      return resp;
    }).catch(function() {
      return caches.match(key);
    })
  );
});
```

Two strategies, depending on what's requested:

**Network-first (pages, CSS, article data):** try the network. If it works, save a copy and return it. If the reader is offline, return the saved copy. Readers always get fresh news when they're online.

**Cache-first (images):** use the saved copy if there is one; it's instant. Otherwise download it and save it for next time. Logos rarely change, so this is safe.

**Other websites are left alone.** Requests to the weather services go straight to the network. The page handles those itself (see the weather section in [02-javascript.md](02-javascript.md)).

**Why `key` drops the query string:** the page loads `style.css?v=1a2b3c4d`, and the `?v=` part changes whenever the CSS changes. Saving under the plain path keeps one copy instead of a new one each time.

```js
function saveResponse(e, key, resp) {
  if (!resp.ok) return;
  var clone = resp.clone();
  e.waitUntil(
    caches.open(CACHE).then(function(cache) {
      return cache.put(key, clone);
    })
  );
}
```

**Why `resp.clone()`?** A response can only be read once. We need to save it *and* hand it to the page, so we make a copy: one for the cache, one for the browser. Error responses (`!resp.ok`) are never saved.

---

## The PWA manifest

`static/manifest.json` tells the browser how the installed app should look:

```json
{
  "name": "the scoff - a good feed of NL news",
  "short_name": "the scoff",
  "start_url": "./",
  "display": "standalone",
  "background_color": "#ffffff",
  "theme_color": "#111111",
  "icons": [...]
}
```

- `display: "standalone"`: hides the browser's address bar, so it looks like an app
- `theme_color`: colours the status bar on phones
- `icons`: used on the home screen; `"purpose": "maskable"` versions adapt to different icon shapes on different phones

---

## Key takeaway

Service workers are powerful but simple at heart: they sit between your page and the network, and you write the rules for each request. The Cache API is like `localStorage`, but for whole web responses instead of strings.
