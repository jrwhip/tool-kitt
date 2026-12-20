---
stack: turbo-jam
title: Turbo JAM
apply_to: "**/*.html,**/*.css,**/*.js"
---

## Turbo JAM (static site with Hotwire Turbo)

Applies to the site's `*.html`, `*.css` and `*.js` files, plus
`amplify.yml`, `tools/build.mjs`, `tests/` and the CMS config when a
change touches them. The site is plain HTML, CSS and ES modules with
Hotwire Turbo, tested with Playwright and hosted on AWS Amplify. Where
the project's own `AGENTS.md` or `CLAUDE.md` is more specific, the
project wins.

Severity: **Important** marks a change that breaks for visitors, breaks
when deployed, leaves the stack, or leaves a gap in the tests. **Nit**
marks a convention miss.

### Turbo lifecycle

- Important: a `<script>` inside `<body>`, or setup code run from
  `DOMContentLoaded`, `window.onload` or `load`. Pages reached by Turbo
  navigation never run it, or run it again on every visit.
- Important: an event listener bound to a page element instead of
  delegated on `document`. It is gone after the next visit.
- Important: `turbo:load` code that is not safe to run twice on the same
  DOM (it appends, toggles, increments or binds).
- Important: visitor state (open menu, status message, injected markup)
  with no reset on `turbo:before-cache`.
- Important: Turbo loaded from `<body>`, loaded twice, loaded from a CDN
  instead of `vendor/`, or vendored with no recorded version.
- Important: tracked `<link>` or `<script>` tags that differ between
  pages. The head block must be identical on every page.

### Assets and paths

- Important: a reference to anything outside the repository root (a
  `../` path above the root, an absolute file path, a sibling project).
- Important: a relative URL to a local page or asset, above all in
  `404.html`. Use root-absolute URLs.
- Important: a local CSS or JS URL without a `?v=` version or without
  `data-turbo-track="reload"`; on a site without a CMS build, a changed
  CSS or JS file whose `?v=` was not raised on every page.
- Nit: a link to `about.html` or `/about.html` instead of the clean URL
  `/about`.

### Forms

- Important: a same-origin form without `data-turbo="false"` that posts
  to an endpoint answering 200 (Turbo needs a 303; the visitor sees
  nothing happen).
- Important: a form with no in-page failure message, an endpoint missing
  from the coder spec, or a form without its four tests. No test may
  send a real submission.

### Content and CMS

- Important: content rendered in the browser at run time (a `fetch` of a
  content file, a JSON import, markup built from data). Content is
  rendered at build time.
- Important: a slot with no content key, a key with no slot, a CMS field
  with no key, the CMS set to edit an HTML file, or raw HTML from content
  inserted without escaping.
- Important: a dependency added to `tools/build.mjs`, or a second build
  script.

### Stack boundaries

- Important: a build step on a site without a CMS (a command in
  `amplify.yml`, a generated file, a `dist/` directory).
- Important: a framework, bundler, preprocessor, TypeScript or include
  mechanism added, or a package from `node_modules` that reaches the
  browser. Node is a development and deploy tool only.
- Important: an endpoint, function or generated client the project would
  own while `kitt.yml` declares `api_contract: { kind: none }`.

### Hosting

- Important: a rule rewriting unknown paths to `/index.html` on a
  multi-page site, or no `404.html`.
- Important: `amplify.yml` publishing everything from the repository
  root on a site without a CMS, exposing tests, tools and specs.
- Nit: a hosting behaviour stated as fact that nobody has seen on a real
  deploy. It should read "confirm on first deploy".

### Tests and markup

- Important: a new or removed page without the matching change to
  `pages` and `linksTo` in `tests/site.js`.
- Important: a standard check deleted, skipped or weakened, or a visual
  baseline added or updated, or its threshold loosened, without the
  owner's approval.
- Important: an interactive feature tested only after a direct page load
  and never after a Turbo navigation.
- Important: a page without exactly one `<h1>`, without `lang`, or with a
  control that has no label; `html-validate` errors, or a rule disabled
  with no recorded reason.
- Nit: a test pinned to owner-editable text.

Deep review is done by the kitt Turbo JAM pack's perfectionist reviewer
agent (`kitt-turbo-jam-perfectionist-reviewer`), which reads the full
reference set and runs the site's checks. These rules are the checkable
subset for automated code review.
