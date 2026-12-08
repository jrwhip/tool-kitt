---
name: kitt-build-turbo-jam-sites
description: "Build and maintain Turbo JAM sites: plain hand-written HTML, CSS and vanilla ES modules with Hotwire Turbo, no framework and no bundler, deployed by AWS Amplify Hosting, tested with Playwright, with optional Sveltia CMS editing for site owners. Use when building a Turbo JAM site, adding Sveltia CMS to a static site, debugging Turbo Drive navigation, or rebuilding a framework site as plain HTML."
---

<essential_principles>
A Turbo JAM site is a website for a small business or an individual: hand-written HTML pages, one stylesheet, one ES module, and Hotwire Turbo for fast navigation. One repo is one site, deployed from Git by AWS Amplify Hosting. The same conventions hold on every site, so a new site never starts from zero and an agent arriving at any of them knows where things are.

**The files are the site.** A site without the CMS has no build step: what is in the repo is what is deployed. Do not add a framework, a bundler, a preprocessor, TypeScript, or a build step. If a requirement seems to need one, stop and ask.

**One exception, one script.** A site with the CMS runs `node tools/build.mjs` at deploy time. It is dependency-free and writes the owner's content into the HTML, so search engines and link previews receive real text. Content is never fetched by the browser. The CMS edits data files, never HTML.

**Turbo changes how page JavaScript must be written.** Turbo replaces `<body>` on each visit and keeps scripts alive. Scripts load once in `<head>` as modules. Listeners are delegated on `document`. Per-page setup runs on `turbo:load` and is idempotent. `DOMContentLoaded` is not used. Code written the usual way works on the first page and fails after the first click.

**The repo is the whole world.** The host sees only the repo. Every URL is root-absolute, and nothing references a file outside the repo root. Shared code is copied in.

**No API of its own.** The project declares `api_contract: { kind: none }` in `kitt.yml`. Forms post to external services, recorded in the coder spec.

**Pages are tested as visitors meet them.** Every page is checked on a direct load and when reached by Turbo navigation. The page list in `tests/site.js` is the inventory, and the suite fails when it is incomplete.

**The references override training data.** Most Turbo material assumes a Rails server, and most static-site material assumes a generator. Neither fits. Read the reference for the task before writing anything, and re-check exact config keys against the linked documentation.
</essential_principles>

<intake>
**Ask the user:**

What would you like to do?
1. Start a new site
2. Add or change pages, styles, or behaviour on an existing site
3. Fix navigation or JavaScript that misbehaves under Turbo
4. Add or change a form
5. Let the owner edit content (Sveltia CMS), or change what they can edit
6. Deploy, preview a branch, or configure hosting
7. Write or fix tests, visual baselines, or accessibility checks
8. Rebuild an existing framework or site-builder site without changing how it looks
9. Something else

**Then read the reference from `references/` and follow it.** Skip the question when the request already answers it.
</intake>

<routing>
| Response | Reference |
|----------|-----------|
| 1, "new site", "start", "scaffold", "starter" | `references/site-structure.md`, then copy `starter/` |
| 2, "page", "layout", "css", "nav", "kit", "cache" | `references/site-structure.md` |
| 3, "turbo", "navigation", "reload", "back button", "frame", "stream", "listener" | `references/turbo-drive.md` + `references/site-structure.md` |
| 4, "form", "contact", "submit", "endpoint" | `references/forms.md` |
| 5, "cms", "sveltia", "owner", "content", "slot", "sign in", "hours" | `references/content-cms.md` |
| 6, "deploy", "amplify", "branch", "preview", "redirect", "404", "headers", "domain" | `references/amplify-hosting.md` |
| 7, "test", "playwright", "visual", "baseline", "screenshot", "axe", "coverage" | `references/testing.md` |
| 8, "rebuild", "migrate", "convert", "angular", "react", "site builder" | `references/rebuilding-a-framework-site.md` + `references/testing.md` |
| 9, other | Clarify, then select references |
</routing>

<verification_checklist>
After every change:

- Suite passes: `npx playwright test --grep-invert @visual`
- HTML check passes: `npx html-validate --config htmlvalidate.json "*.html"`
- CMS site: `node tools/build.mjs` exits 0 (the suite runs it; run it directly to read its messages)
- New or removed page: `pages` and `linksTo` in `tests/site.js` updated in the same change
- No `<script>` in `<body>`; no `DOMContentLoaded`; no listener bound to an element; `turbo:load` setup safe to run twice
- Head block identical on every page; every local CSS and JS URL root-absolute with `?v=` and `data-turbo-track="reload"`; `?v=` raised when a CSS or JS file changed on a no-CMS site
- No path leaves the repo root; no new dependency reaches the browser
- Form: `data-turbo="false"`, result shown in the page, endpoint recorded in the coder spec, four form tests present
- CMS content: field, content key and slot changed together; content rendered at build time
- Appearance must not change: `npx playwright test --grep @visual` passes against operator-approved baselines; no baseline updated without the operator
- Hosting: no rewrite of unknown paths to `/index.html`; anything not yet seen working on Amplify is reported as "confirm on first deploy"
</verification_checklist>

<reference_index>
All in `references/`:

**Structure and conventions:** site-structure
**Navigation:** turbo-drive
**Forms:** forms
**Owner-editable content:** content-cms (Sveltia config, slot syntax, build script, sign-in, local editing)
**Hosting:** amplify-hosting
**Testing:** testing (Playwright, standard checks, visual baselines, accessibility, HTML check)
**Rebuilds:** rebuilding-a-framework-site

**Starter files** in `starter/`: a working two-page site with tools, tests and hosting config. Copy it; do not retype it. It does not contain Turbo: fetch the pinned version as `references/site-structure.md` describes.
</reference_index>
