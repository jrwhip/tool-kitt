# Coder Spec - TODO: site name

> **Stack:** Turbo JAM. Hand-written HTML, CSS and vanilla ES modules; Hotwire Turbo 8.0.23 (vendored); no framework, no bundler; AWS Amplify Hosting; optional Sveltia CMS with one deploy-time script.
> **This file:** stack-pre-filled starting point. Adjust per site; do not start from scratch.
> **For the deep version with every consideration spelled out:** the generic `coder-spec.template.md` in the crew pack's templates (fetch via `get_pack_template`, `pack="crew"`, `name="coder-spec.template.md"`). The stack's conventions in full are in the `kitt-build-turbo-jam-sites` skill.

---

## Migration Context

Structural decisions for this session live here. Examples:

- Rebuild of an existing site: `[TODO if applicable: old site URL, pages in scope, URLs that change]`
- Appearance must be preserved: `[TODO if applicable: yes/no, who approves baselines]`
- Excluded scope: `[TODO if applicable]`

If this is a new site, write `No structural changes this session; implement REQs as written.`

---

## Site Mode

`[TODO: keep one line, delete the other.]`

- **No CMS.** This project has no build step. The deployed site is the repo's files as written.
- **CMS.** The owner edits content through Sveltia CMS. The one build step is `node tools/build.mjs`, which writes `dist/`.

---

## Build and Test Commands

The coder runs these before reporting any requirement as ready for the tester.

| Purpose | No CMS | CMS |
|---|---|---|
| Install dev tooling | `npm install`, then `npx playwright install chromium` | same |
| Build | none: no build step | `node tools/build.mjs` |
| Serve locally | `node tools/serve.mjs` (port 8080) | `node tools/build.mjs && node tools/serve.mjs --root dist` |
| Serve-and-load check | `npx playwright test tests/pages.spec.js --grep "loads directly"` | same (it runs the build first) |
| Run all tests | `npx playwright test --grep-invert @visual` | same |
| Static analysis (HTML) | `npx html-validate --config htmlvalidate.json "*.html"` | also `npx html-validate --config htmlvalidate.json dist` after a build |
| Visual check | `npx playwright test --grep @visual` | same |
| Refresh vendored Turbo | `npm run vendor:turbo` | same |

Tool versions: `@playwright/test` 1.65.2, `html-validate` 11.27.0, `@axe-core/playwright` 4.14.1. Node is a development and deploy tool only; nothing from `node_modules` is served.

**Build condition for the coverage gate.** No CMS: there is no build, so the condition is the serve-and-load check above: the site serves and every page in the inventory loads with status 200 and no console error. CMS: `node tools/build.mjs` exits 0, and the serve-and-load check passes against `dist/`.

Open pages through `tools/serve.mjs`, never from the file system: module scripts do not load over `file://`.

---

## Source Layout

| Concern | Path |
|---|---|
| Pages | `*.html` at the repo root; a nested URL is a folder with `index.html` |
| Not-found page | `404.html` |
| Styles | `css/` |
| Behaviour | `js/site.js` (ES module) |
| Images | `img/`; CMS uploads in `img/uploads/` |
| Vendored Turbo | `vendor/turbo.es2017-esm.js` (DO NOT EDIT; version in its banner and in the `vendor:turbo` script) |
| Shared base, copied in | `kit/` |
| Local and test server | `tools/serve.mjs` |
| Tests | `tests/` (the tester's; the coder does not edit them) |
| Hosting config | `amplify.yml`, `customHttp.yml` |
| CMS admin (CMS only) | `admin/index.html`, `admin/config.yml` |
| Content (CMS only) | `content/*.json` |
| Build script (CMS only) | `tools/build.mjs`, output in `dist/` (never committed) |

`base_package` does not apply. Omit it from `kitt.yml`. In `kitt.yml`, `target_source_root` is `.` and `test_root` is `tests`.

---

## Architecture Patterns

### Pages
- One file per page, linked by clean root-absolute URL (`/about`, `/services/`). Never `about.html` in a link.
- Header, footer and navigation are repeated in every page, including `404.html`. A change to one is a change to all, in one commit.
- Every page has one `<h1>`, a `<title>`, and `lang` on `<html>`.

### Head block
- Identical on every page: the stylesheet link, Turbo, then the site script, each root-absolute, each with a `?v=` query and `data-turbo-track="reload"`.
- Turbo loads once, in `<head>`, as `<script type="module" src="/vendor/turbo.es2017-esm.js?v=…">`.
- No `<script>` in `<body>`.

### JavaScript under Turbo
- Listeners are registered once at module top level, on `document`, and match their target inside the handler.
- Per-page setup runs in a `turbo:load` listener and gives the same result when run twice on the same DOM.
- Visitor state is reset in a `turbo:before-cache` listener.
- `DOMContentLoaded` and `load` are not used.

### Cache-busting
- No CMS: when a CSS or JS file changes, raise its `?v=` number on every page in the same commit.
- CMS: `tools/build.mjs` stamps a content hash into each `?v=`; the source value is left alone.

### Paths
- Every URL to a local file starts with `/`.
- Nothing references a file outside the repo root. Shared code is copied into `kit/`.

### Content (CMS only)
- The CMS edits `content/*.json`. It never edits HTML.
- Pages mark content with slots: `data-cms-text="{site.name}"`, `data-cms-href="tel:{site.phone|tel}"`, and `<!--cms-each:site.hours-->` … `<!--/cms-each-->` around one item's markup. Every slot keeps a default so the unbuilt page reads sensibly.
- A field in `admin/config.yml`, its key in the content file, and its slot in a page change together. `node tools/build.mjs` fails on a slot with no key and on a key with no slot.
- Content is rendered at build time. No page fetches content in the browser.
- `tools/build.mjs` stays dependency-free.

### Forms
- `data-turbo="false"` and `data-fetch-form` on the form; the delegated `submit` handler in `js/site.js` posts with `fetch` and writes success or failure into the form's `[data-form-status]` element.
- A plain form with no handler is allowed only when the endpoint is confirmed to answer with a 303 redirect.

---

## API Contract and External Endpoints

`kitt.yml` declares `api_contract: { kind: none }`. This project exposes and consumes no machine-readable API. There is no contract to cite, no generated client, and no handoff contract.

Endpoints outside the repo that the site talks to are external services. They are listed here and nowhere else.

| Used by (page, form) | Endpoint | Operated by | Request | Success response | CORS confirmed |
|---|---|---|---|---|---|
| `[TODO: /about, contact form]` | `[TODO: URL]` | `[TODO: form service or developer's function]` | `[TODO: POST form data or JSON]` | `[TODO: 2xx or 303 to /thanks]` | `[TODO: yes, for which origins]` |

Other third-party resources (maps, fonts, analytics, booking widgets): `[TODO: list each with its purpose, or write "none"]`.

If a requirement needs an endpoint this project would implement or own, STOP and flag it as a declaration mismatch. Do not add it.

---

## Hosting

- `amplify.yml` at the repo root is the build configuration. No CMS: empty command list and an explicit `artifacts.files` list. CMS: `node tools/build.mjs`, `baseDirectory: dist`.
- A new top-level folder or root file must be added to `artifacts.files` (no CMS) or to `PUBLISH_DIRS` / `PUBLISH_FILES` in `tools/build.mjs` (CMS), or it will not be deployed.
- Redirect rules live in the Amplify console and apply to every branch of the app. Rules this site needs: `[TODO: the 404 rule; any 301 rules]`.
- Confirmed on first deploy: `[TODO: date and what was checked, or "not yet deployed"]`. Until this line is filled, report hosting behaviour as "confirm on first deploy".

---

## Styling

- Plain CSS in `css/`. No preprocessor, no utility framework added by build.
- One site stylesheet where possible. A page-specific stylesheet changes the head block between pages and needs `data-turbo-track="dynamic"`.
- Custom properties for colours and spacing at `:root`.
- Rebuilds: ported compiled CSS stays byte-for-byte unchanged until the visual comparisons pass.

---

## Anti-Patterns (auditor surfaces these as BLOCKERs)

- A `<script>` in `<body>`, or site code hung on `DOMContentLoaded` / `load`.
- A listener bound to a page element instead of delegated on `document`.
- `turbo:load` code that appends, toggles or binds, so it misbehaves on a restored page.
- A reference to a file outside the repo root.
- A local CSS or JS URL with no `?v=` or no `data-turbo-track="reload"`, or head blocks that differ between pages.
- A Turbo-intercepted form (same-origin action, no `data-turbo="false"`) posting to an endpoint that answers 200.
- Content fetched and rendered in the browser.
- A slot with no content key, or a content key with no slot.
- The CMS configured to edit HTML.
- A build step on a no-CMS site; a dependency in `tools/build.mjs`; a framework, bundler, preprocessor or TypeScript anywhere.
- A rule that rewrites unknown paths to `/index.html`.
- An endpoint or generated client the project would own.
- Edits to `vendor/turbo.es2017-esm.js`.

---

## Coverage Gate

The five-condition gate (the orchestrator owns and enforces it; the tester records `coverage_status`; the auditor independently re-verifies). This stack's parameters:

1. Build. No CMS: this project has no build step; the serve-and-load check passes. CMS: `node tools/build.mjs` exits 0 and the serve-and-load check passes.
2. Full suite. `npx playwright test --grep-invert @visual` exits 0.
3. Traceability and coverage measure. Every acceptance criterion maps to a named test. The measure is counted, not a percentage: every page, every navigation path, and every form has its named tests (see the tester spec).
4. API surface. Not applicable: `api_contract.kind` is `none`.
5. Static analysis. `npx html-validate --config htmlvalidate.json "*.html"` reports no errors (CMS: `dist` as well).

---

## Spec Maintenance

When `spec_writes` is ON (`kitt.yml` `specs.spec_writes`; default OFF), the coder amends this spec when a new pattern emerges. Examples that belong here the moment they are used:

- A new scripted behaviour and how it is reset before Turbo caches the page.
- A new content file or a new slot filter in `tools/build.mjs`.
- A new external endpoint or third-party resource (add the table row in the same change).
- Anything learned from a real deploy that replaces a "confirm on first deploy" note.

Two inconsistent patterns are NEVER tolerated. If the new pattern replaces an old one, rewrite the old usage.
