# CSS Concepts

The site's styles are in `static/style.css`. This document walks through the key CSS concepts used.

---

## 1. CSS custom properties (variables)

```css
:root {
  --bg: #ffffff;
  --text: #121212;
  --text-muted: #5a5a5a;
  --rule: #e2e2e2;
  /* ... */
}

[data-theme="dark"] {
  --bg: #121212;
  --text: #ececec;
  --text-muted: #a8a8a8;
  --rule: #2e2e2e;
}
```

Custom properties (names starting with `--`) are defined on `:root` (the `<html>` element) and used throughout the stylesheet with `var()`:

```css
body {
  background: var(--bg);
  color: var(--text);
}
```

**Why this matters:** instead of finding and changing every colour for dark mode, we redefine the variables. Every `var(--bg)` picks up the new value as soon as `data-theme="dark"` is set on `<html>`.

---

## 2. Dark mode: three layers

```css
/* 1. Default (light) */
:root { --bg: #ffffff; }

/* 2. The reader chose dark with the toggle */
[data-theme="dark"] { --bg: #121212; }

/* 3. The reader hasn't chosen, but their device is in dark mode */
@media (prefers-color-scheme: dark) {
  :root:not([data-theme]) { --bg: #121212; }
}
```

`:root:not([data-theme])` means "only when the reader hasn't picked a theme". Once they use the toggle, their choice wins over the device setting.

---

## 3. Flexbox layout

Each article row puts the time, the logo and the headline on one line:

```css
.article-row {
  display: flex;
  align-items: baseline;
  gap: 0.75rem;
}

.article-time {
  flex-shrink: 0;
  min-width: 4.2rem;
  text-align: right;
}
```

- `display: flex`: the children sit side by side in a row
- `align-items: baseline`: lines up the bottoms of the text, so a small time and a large headline still look level
- `gap`: space between items (simpler than margins)
- `flex-shrink: 0`: the time never squeezes narrower; the headline takes the remaining space

---

## 4. Responsive design with `@media`

```css
@media (max-width: 640px) {
  .dateline {
    flex-direction: column;
    text-align: center;
  }
  .article-row { gap: 0.55rem; padding: 0.65rem 0; }
  .article-time { min-width: 3.4rem; font-size: 0.68rem; }
}

@media (min-width: 1100px) {
  .article-title { font-size: 1.1rem; }
}
```

`@media (max-width: 640px)` means "only when the screen is 640px wide or less" (phones). There, the date and weather stack instead of sitting side by side, and the spacing tightens. Wide screens get slightly larger headlines.

---

## 5. Accessibility: skip link

```css
.skip-link {
  position: absolute;
  top: -100%;
}
.skip-link:focus {
  top: 0;
}
```

This link sits off-screen until a keyboard user presses Tab. Then it appears at the top and lets them jump straight to the feed, past the header and source bar.

---

## 6. Classes on `<html>` as switches

JavaScript adds classes to the `<html>` element, and the CSS reacts to them:

```css
/* "Icons only" mode hides the source names in the bar */
.minimal .filter-text { display: none; }

/* The reader collapsed the source bar */
.filters-collapsed .filters-inner { display: none; }
.filters-collapsed .filters-expand { display: flex; }
```

The descendant selector `.minimal .filter-text` matches any `.filter-text` inside an element with the class `minimal`. One class on `<html>` changes the whole page.

The source buttons work the same way: JavaScript adds `.dimmed` and `.active`, and the CSS styles them:

```css
.filter-btn.dimmed { opacity: 0.4; }
.filter-btn.active { font-weight: 700; border-bottom-color: var(--rule-heavy); }
```

---

## 7. Respecting reduced motion

```css
@media (prefers-reduced-motion: reduce) {
  .icon-btn.attention { animation: none; }
}
```

Some readers ask their device for less motion. This media query turns animations off for them.

---

## 8. Box model reset

```css
* { margin: 0; padding: 0; box-sizing: border-box; }
```

- Removes the browser's default margins and padding (which differ between browsers)
- `box-sizing: border-box` makes `width` include padding and borders, which is easier to reason about than the default (`content-box`)

---

## 9. Units used

| Unit | Used for | Meaning |
|------|----------|---------|
| `rem` | Font sizes, padding, gaps | Relative to the root font size (usually 16px) |
| `em` | Parts of the masthead | Relative to the element's own font size |
| `px` | Logos, borders, icon buttons | Exact pixel values |
| `%` | Skip link and tip positions | Relative to the parent |
| `vw` | Masthead size, picker width | Viewport (screen) width |
