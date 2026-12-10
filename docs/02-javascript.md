# JavaScript Walkthrough

All JavaScript in this project lives in three places:

- **Inline `<script>` in `templates/index.html`**: the feed page
- **Inline `<script>` in `templates/search.html`**: the search page
- **`static/sw.js`**: the service worker (covered in [04-service-worker.md](04-service-worker.md))

There is no build toolchain, no bundler, no npm. Just plain JavaScript that runs directly in the browser. The snippets below are taken from the real code, sometimes shortened.

---

## 1. Preventing a flash of the wrong theme

```html
<script>
  (function() {
    var r = document.documentElement;
    var theme = localStorage.getItem('theme');
    if (theme) r.setAttribute('data-theme', theme);
    if (localStorage.getItem('minimal') === 'true') r.classList.add('minimal');
    if (localStorage.getItem('filtersCollapsed') === 'true') r.classList.add('filters-collapsed');
  })();
</script>
```

This small script is in the `<head>`, before the page is drawn. It runs immediately.

**Concepts demonstrated:**
- **IIFE** (Immediately Invoked Function Expression): `(function() { ... })()` runs the function right away and keeps its variables out of the global scope
- **`localStorage`**: browser storage that lasts between visits (key-value pairs, strings only)
- **`document.documentElement`**: the `<html>` element
- **`setAttribute`** and **`classList`**: two ways to change an element's attributes and classes

**Why it's in the `<head>`:** if it waited until the end of `<body>`, the page would flash in light mode before switching to dark. Reading the preference *before* the browser paints avoids that flicker.

---

## 2. Dark mode toggle

```js
document.getElementById('theme-toggle').addEventListener('click', function() {
  var t = root.getAttribute('data-theme');
  var dark = t === 'dark' || (!t && window.matchMedia('(prefers-color-scheme: dark)').matches);
  var next = dark ? 'light' : 'dark';
  root.setAttribute('data-theme', next);
  localStorage.setItem('theme', next);
});
```

**Concepts demonstrated:**
- **`addEventListener()`**: run a function when something happens (here, a click)
- **`window.matchMedia()`**: asks about the reader's device settings (here, whether the system is in dark mode)
- **Ternary operator**: `condition ? valueIfTrue : valueIfFalse`
- **`localStorage.setItem()`**: saving the choice for next time

**How the theme actually switches:** setting `data-theme="dark"` on `<html>` makes the CSS use a different set of colour variables (see [03-css.md](03-css.md)). The JavaScript never changes a colour directly. It flips a switch that the CSS responds to.

---

## 3. Data from Python, used in JavaScript

The list of sources lives in `sources.json`, which only Python reads. The template writes that list into the JavaScript while the site is being built:

```js
var defaultSlugs = [{% for source in sources %}{% if source.default == true or (source.type == 'news' and source.default != false) %}'{{ source.slug }}', {% endif %}{% endfor %}];
```

After the build, the browser just sees a plain array:

```js
var defaultSlugs = ['cbc', 'ntv', 'saltwire', 'independent', 'vocm', 'honourableandhack', 'unclegnarley', 'govnl', ];
```

The reader's own choices are stored in `localStorage`. If they haven't chosen yet, the defaults are used:

```js
var stored = localStorage.getItem('enabledSources');
var enabledSources = stored ? JSON.parse(stored) : defaultSlugs.slice();
```

**Concepts demonstrated:**
- **Two languages in one file**: `{% ... %}` and `{{ ... }}` are Jinja2 (Python) and run on GitHub's servers. Everything else runs in the browser.
- **`JSON.parse()`**: turns the saved string back into an array
- **`.slice()`**: makes a copy, so changing `enabledSources` never changes `defaultSlugs`

---

## 4. Building the source picker with the DOM

The gear opens a list of sources. It isn't in the HTML at all: JavaScript builds it each time it opens.

```js
function makeSourceBtn(slug) {
  var btn = document.createElement('button');
  btn.className = 'source-pick-btn';
  var isOn = enabledSources.indexOf(slug) !== -1;
  if (isOn) btn.classList.add('selected');

  var span = document.createElement('span');
  span.textContent = sourceNames[slug];
  btn.appendChild(span);

  btn.addEventListener('click', function(e) {
    e.stopPropagation();
    if (enabledSources.indexOf(slug) !== -1) {
      enabledSources = enabledSources.filter(function(s) { return s !== slug; });
    } else {
      enabledSources.push(slug);
    }
    saveEnabledSources();
    applyFilters();
    renderSourceList();
  });
  return btn;
}
```

**Concepts demonstrated:**
- **`document.createElement()`** and **`appendChild()`**: making new elements and putting them on the page
- **`textContent`**: setting text safely (unlike `innerHTML`, it can't inject HTML)
- **`.indexOf() !== -1`**: checking whether an array contains a value
- **`.filter()`**: making a new array without one item
- **`e.stopPropagation()`**: stops the click from also reaching the page behind, which would close the picker
- **Closures**: each button's click function remembers its own `slug`

**Pattern: change the data, then redraw.** A click changes `enabledSources`, saves it, then calls `applyFilters()` and `renderSourceList()` to make the page match.

---

## 5. Source filtering

Each article row carries its source in a `data-` attribute:

```html
<article class="article-row" data-source="cbc">
```

```js
var viewMode = 'all';

function applyFilters() {
  articles.forEach(function(article) {
    var src = article.getAttribute('data-source');
    var show = viewMode === 'all' ? isEnabled(src) : src === viewMode;
    article.style.display = show ? '' : 'none';
  });
  // ...also hides empty date headings and updates the buttons...
}

buttons.forEach(function(btn) {
  btn.addEventListener('click', function() {
    var src = btn.getAttribute('data-source');
    viewMode = src === viewMode ? 'all' : src;
    applyFilters();
  });
});
```

Clicking a source in the bar shows only that source. Clicking it again goes back to all of them.

**Concepts demonstrated:**
- **`data-*` attributes**: custom HTML attributes for storing data on elements
- **`querySelectorAll()`** and **`.forEach()`**: selecting many elements and looping over them
- **`element.style.display`**: setting CSS from JavaScript (`'none'` hides, `''` goes back to normal)

**Pattern: one source of truth.** There is one `viewMode` variable and one `applyFilters()` function that makes the page match it. This is the same idea behind frameworks like React, done by hand.

---

## 6. Visited link tracking

```js
var visited = JSON.parse(localStorage.getItem('visited') || '[]');
var visitedSet = new Set(visited);

document.querySelectorAll('.article-title a').forEach(function(a) {
  if (visitedSet.has(a.href)) a.classList.add('visited');
  a.addEventListener('click', function() {
    if (!visitedSet.has(a.href)) {
      visitedSet.add(a.href);
      visited.push(a.href);
      if (visited.length > 500) visited = visited.slice(-500);
      localStorage.setItem('visited', JSON.stringify(visited));
    }
    a.classList.add('visited');
  });
});
```

**Concepts demonstrated:**
- **`JSON.parse()` / `JSON.stringify()`**: converting between arrays and strings (localStorage only stores strings)
- **`|| '[]'`**: a fallback when nothing has been saved yet
- **`Set`**: a collection of unique values with a fast `.has()` check
- **`.slice(-500)`**: keeping only the last 500, so storage doesn't grow forever

**Why not CSS `:visited`?** Browsers limit what `:visited` can style, for privacy. Keeping our own list gives full control.

---

## 7. Weather: `fetch` and Promises

The weather strip asks open-meteo.com for the current weather in the reader's towns:

```js
var url = 'https://api.open-meteo.com/v1/forecast' +
  '?latitude=' + cities.map(function(c) { return c.lat; }).join(',') +
  '&longitude=' + cities.map(function(c) { return c.lon; }).join(',') +
  '&current=temperature_2m,apparent_temperature,weather_code,wind_speed_10m,wind_gusts_10m' +
  '&daily=temperature_2m_max,temperature_2m_min&forecast_days=1' +
  '&wind_speed_unit=kmh&timezone=auto';

fetch(url).then(function(r) {
  if (!r.ok) throw new Error('weather ' + r.status);
  return r.json();
}).then(function(data) {
  // build the cache object, save it, and draw the boxes
}).catch(function() {
  render(readCache(), true);  // show the last saved weather, marked offline
});
```

The result is saved in `localStorage` with the time it was fetched. For the next 15 minutes the saved copy is used instead of asking again.

**Concepts demonstrated:**
- **`fetch()`**: requesting data from another website. It returns a **Promise**, a value that arrives later.
- **`.then()` chains**: each step runs when the one before it finishes
- **`.catch()`**: runs if any step fails (no internet, server down)
- **`.map()` and `.join()`**: turning an array of towns into `47.56,48.95,...` for the URL
- **Caching**: saving a result with a timestamp to avoid repeat requests

Searching for a town works the same way. If no NL town matches, the picker asks open-meteo's place search, so readers from away can add their own town.

---

## 8. First-visit tips

New visitors see small tips beside the gear and the weather "+". The same function makes both:

```js
function firstTip(key, text, side, onGo) {
  var seenKey = 'tipSeen:' + key;
  if (localStorage.getItem(seenKey)) return null;
  var tip = document.createElement('span');
  tip.className = 'first-tip first-tip-' + side;
  // ...a button with the text, and a × button...
  tip.dismiss = function() {
    localStorage.setItem(seenKey, '1');
    tip.remove();
  };
  go.addEventListener('click', function(e) { e.stopPropagation(); tip.dismiss(); onGo(); });
  close.addEventListener('click', function(e) { e.stopPropagation(); tip.dismiss(); });
  return tip;
}
```

**Concepts demonstrated:**
- **Functions as values**: `onGo` is a function passed in, so each tip can do something different when tapped
- **Returning `null`**: the caller checks `if (tip)` before using it
- **Adding a method to an element**: `tip.dismiss` lets other code close the tip

---

## 9. Search: loading data in pieces

The whole archive is too big to load at once, so it's split into one file per year. The search page loads the list of years, then the newest year:

```js
function fetchJson(url) {
  return fetch(url).then(function(r) {
    if (!r.ok) throw new Error(url + ' ' + r.status);
    return r.json();
  });
}

fetchJson('data/years.json').then(function(years) {
  // load the newest year now; older years load on the first search
});
```

Older years load only when someone searches, and their matches are added as each year arrives.

**Concepts demonstrated:**
- **A helper that returns a Promise**: `fetchJson` can be reused for every file
- **Loading only what's needed**: the page is ready quickly, and most visitors never download old years

---

## Patterns worth noting

### No frameworks
The site uses no libraries in the browser. Everything is plain JavaScript and DOM APIs. For a project this size, a framework would add complexity without benefit.

### Each feature in its own IIFE
The code is grouped into a few `(function() { ... })()` blocks, such as one for sources and filtering and one for the time and weather. Variables stay inside their block and can't clash.

### Progressive enhancement
The feed works without JavaScript: Python has already put every article into the HTML. JavaScript adds filtering, themes, weather and visited tracking on top. If it fails to load, readers still see the news.
