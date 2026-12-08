<overview>
Turbo version: 8.0.23. This file covers what Turbo does on a static host, what it needs from the pages, and which Turbo features do not work without a server that renders responses. Sources: the Turbo handbook (`turbo.hotwired.dev/handbook/drive`, `/handbook/building`, `/handbook/frames`, `/handbook/streams`) and `turbo.hotwired.dev/reference/attributes`.
</overview>

<what_drive_does>
Turbo Drive intercepts clicks on same-origin links and same-origin form submissions, fetches the next page, replaces `<body>`, and merges `<head>`. The JavaScript context survives, so modules loaded in `<head>` run once per full page load, not once per page.

- A script that is new in the next page's `<head>` is evaluated once.
- A script in `<body>` is evaluated on every render. `data-turbo-eval="false"` on the script opts it out. This stack keeps scripts out of `<body>`.
- `.html` and extensionless URLs are visitable. Since 8.0.6 Turbo skips a blocklist of extensions (`Turbo.config.drive.unvisitableExtensions`: pdf, json, xml, txt, svg, zip, image types and others) and leaves those links to the browser.
- Links to other origins are left to the browser.
</what_drive_does>

<events>
| Event | Fires | Use it for |
|---|---|---|
| `turbo:load` | first page load and after every visit, including restored cached pages | per-page setup |
| `turbo:before-cache` | before Turbo stores the current page in its cache | teardown: close menus, clear messages |
| `DOMContentLoaded`, `load` | first page load only | nothing on this stack |

Setup on `turbo:load` must be idempotent. On back and forward Turbo restores the cached page, which already carries whatever setup did last time, and fires `turbo:load` again.
</events>

<head_and_assets>
- `data-turbo-track="reload"` on a `<link>` or `<script>`: Turbo does a full reload when the tracked element's HTML differs between the current page and the next. Use it on every local stylesheet and script, and keep those tags identical on every page.
- `data-turbo-track="dynamic"` on a `<link>` or `<style>`: Turbo removes it when the next page does not have it. Use it for a stylesheet only some pages load.
- Page-specific stylesheets without either attribute accumulate in `<head>` as the visitor navigates. Prefer one site stylesheet.
</head_and_assets>

<opting_out>
| Need | Markup |
|---|---|
| One link or form handled by the browser | `data-turbo="false"` on it or on an ancestor |
| A whole page always loaded in full | `<meta name="turbo-visit-control" content="reload">` in that page's head |
| Turbo limited to part of the site | `<meta name="turbo-root" content="/app">` |
| No hover prefetch on a link or section | `data-turbo-prefetch="false"` |
| No hover prefetch anywhere | `<meta name="turbo-prefetch" content="false">` |
| Page never shown as a cached preview | `<meta name="turbo-cache-control" content="no-preview">` |
| Page never cached | `<meta name="turbo-cache-control" content="no-cache">` |

- Hover prefetch is built in and on by default since Turbo 8, after 100 ms of hover. On a static site the cost is one extra GET of a small page; leave it on unless a link has a side effect.
- The CMS admin page is not part of the Turbo site. Link to it with `<a href="/admin/" data-turbo="false">` so the browser loads it directly.
- An element with `data-turbo-permanent` survives navigation. It needs a unique `id`, present on both pages.
</opting_out>

<transitions_and_morphing>
- View transitions need `<meta name="view-transition" content="same-origin">` on both the page being left and the page being entered. Add it to the shared head block or not at all.
- Morphing (`<meta name="turbo-refresh-method" content="morph">`) applies only to a refresh of the current URL. It does nothing for navigation between pages, so a brochure site has no use for it.
</transitions_and_morphing>

<frames>
Turbo Frames work for GET requests on a static host.

```html
<turbo-frame id="menu" src="/menu" loading="lazy">Loading the menu…</turbo-frame>
```

- The fetched page must contain a `<turbo-frame>` with the same `id`. Turbo extracts that element and discards the rest of the page.
- The frame's source is an ordinary page of the site. Keep it a complete, valid page so a direct visit to its URL still works, and list it in `tests/site.js`.
- Links inside a frame navigate the frame. Use `data-turbo-frame="_top"` on a link that should navigate the whole page.
- Content loaded into a frame is not in the HTML a search engine receives for the outer page. Do not put content that must be indexed with the outer page into a lazy frame.
</frames>

<what_does_not_work>
- Server-sent Turbo Streams. A static host cannot answer a form submission with a stream response or push streams over a socket. `Turbo.renderStreamMessage(html)` does work, because it runs in the browser: site JavaScript can build a `<turbo-stream>` string and apply it.
- Turbo-handled form submissions to a static host. See `forms.md`: a POST needs something that answers it, and Turbo requires that answer to be a redirect.
- Anything that depends on the server rendering a different response per request (flash messages, validation errors re-rendered by the server).
</what_does_not_work>

<debugging>
Work through these in order when navigation misbehaves.

1. Is the page served over HTTP? Module scripts do not load over `file://`.
2. Is `window.Turbo` defined in the console? If not, the Turbo `<script>` is missing, not a module, or its URL returns 404.
3. Does every navigation do a full reload? Compare the tracked `<link>` and `<script>` tags of the two pages. Any difference, including a different `?v=`, forces the reload.
4. Does behaviour work on a direct load and fail after navigation? The code is hung on `DOMContentLoaded`, or a listener is attached to an element instead of `document`.
5. Does something appear twice after pressing back? Per-page setup is not idempotent.
6. Does a link do nothing or download? Its extension is on the unvisitable list, or it has `data-turbo="false"`.
7. Console says "Form responses must redirect to another location"? A Turbo-handled form received a 200. See `forms.md`.
</debugging>
