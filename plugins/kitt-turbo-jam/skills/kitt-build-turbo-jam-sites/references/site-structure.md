<overview>
A Turbo JAM site is a small-business or personal website made of hand-written HTML, CSS and vanilla ES modules, with Hotwire Turbo for navigation. One repository holds one site. AWS Amplify Hosting deploys it from Git. There is no framework and no bundler.

Three decisions shape everything below. They are settled; do not reopen them.

- A site without the CMS has no build step. The deployed site is the repo's files as written.
- A site with the CMS has exactly one build step: `node tools/build.mjs`, a dependency-free script that writes CMS content into the HTML at deploy time. See `content-cms.md`.
- A site never references a file outside its own repo root. The host only sees the repo, so shared code is copied in, not linked to.
</overview>

<layout>
```
index.html              home page
about.html              one file per page, at the root, linked as /about
404.html                the not-found page
css/site.css            site styles
js/site.js              site behaviour, one ES module
img/                    images; CMS uploads go to img/uploads/
vendor/turbo.es2017-esm.js   Turbo, vendored at a pinned version
kit/                    the developer's shared base (stylesheet, script), copied in
tools/serve.mjs         local and test server, zero dependencies
tests/site.js           page inventory and test helpers
tests/pages.spec.js     standard page checks
tests/forms.spec.js     one block per form
tests/a11y.spec.js      axe checks
tests/visual.spec.js    @visual comparisons, when the site needs them
playwright.config.js
package.json            dev and deploy tooling only
htmlvalidate.json       HTML checker configuration
amplify.yml             Amplify build settings
customHttp.yml          response headers, only when needed

CMS sites add:
admin/index.html        Sveltia CMS page, served at /admin/
admin/config.yml        what the owner can edit
content/site.json       the content the owner edits
tools/build.mjs         writes content into the pages, output in dist/
```

A page that needs a nested URL is a folder with an `index.html`: `services/index.html` is served at `/services/`.
</layout>

<starting_a_new_site>
1. Copy every file under `starter/` (next to this `references/` folder) into the new repo root, keeping the folder structure.
2. Fetch Turbo at the pinned version. Either command works; do not copy Turbo from another site without checking its version.
   - `npm run vendor:turbo` (downloads `https://unpkg.com/@hotwired/turbo@8.0.23/dist/turbo.es2017-esm.js` into `vendor/`)
   - or `npm pack @hotwired/turbo@8.0.23`, unpack the archive, and copy `package/dist/turbo.es2017-esm.js` into `vendor/`
3. Confirm the version: the first lines of the file read `Turbo 8.0.23`. That banner and the version in the `vendor:turbo` script in `package.json` are the record of what is vendored. Change both together when upgrading.
4. Create `.gitignore` with these lines: `node_modules/`, `dist/`, `test-results/`, `playwright-report/`.
5. Run `npm install`, then `npx playwright install chromium`.
6. Decide whether the site uses the CMS.
   - No CMS: delete `admin/`, `content/` and `tools/build.mjs`; remove every `data-cms-…` attribute and every `<!--cms-each:…-->` / `<!--/cms-each-->` comment from the pages; remove the `build` script from `package.json`; keep Variant A in `amplify.yml`.
   - CMS: keep everything; switch `amplify.yml` to Variant B; follow `content-cms.md`.
7. Replace the example content, pages and styles with the site's own. Update the page list in `tests/site.js` as pages are added.
8. Run `npx playwright test --grep-invert @visual` and `npx html-validate --config htmlvalidate.json "*.html"`. Both must pass before the first commit.

Node is a development and deploy tool here. Nothing from `node_modules` is ever served to a visitor.
</starting_a_new_site>

<page_head>
Every page has the same head block, in this order. Copy it from an existing page; do not retype it.

```html
<link rel="stylesheet" href="/css/site.css?v=1" data-turbo-track="reload">
<script type="module" src="/vendor/turbo.es2017-esm.js?v=8.0.23" data-turbo-track="reload"></script>
<script type="module" src="/js/site.js?v=1" data-turbo-track="reload"></script>
```

- Turbo loads once, in `<head>`, as a module. It sets `window.Turbo` and starts itself. Turbo warns when it is loaded from `<body>`.
- Every URL starts with `/`. The 404 page is served at whatever path was requested, so a relative URL in it breaks at any depth below the root.
- The tracked tags must be character-for-character identical on every page. Turbo compares them between the current page and the next one and does a full page reload when they differ. One page with `/css/site.css` and another with `/css/site.css?v=1` turns every navigation between them into a full reload.
- No `<script>` in `<body>`. Turbo evaluates body scripts again on every render.
</page_head>

<javascript_rules>
Site JavaScript is one or more ES modules loaded in `<head>`. Turbo replaces `<body>` on each visit and keeps the modules alive. The rules follow from that.

1. Register listeners once, at module top level, on `document`, and match the target inside the handler (delegation). A listener attached to an element is lost when the next visit replaces the element.
2. Put per-page setup in a `turbo:load` listener. `turbo:load` fires on the first load and after every visit. `DOMContentLoaded` and `load` fire only on the first page load, so code hung on them never runs for pages reached by navigation.
3. Make setup idempotent: running it twice on the same DOM gives the same result. Turbo restores cached pages on back and forward and fires `turbo:load` again on a DOM that setup has already touched. Set state, do not toggle or append.
4. Undo visitor-specific state in a `turbo:before-cache` listener: open menus, status messages, anything that should not be frozen into the cached copy of the page.

`starter/js/site.js` shows all four.
</javascript_rules>

<links_and_urls>
- Link to pages by clean URL: `href="/about"`, not `href="about.html"` and not `href="/about.html"`. Amplify serves `about.html` at `/about`; `tools/serve.mjs` does the same locally.
- Link to nested pages with the trailing slash: `href="/services/"`.
- Open pages through `node tools/serve.mjs`, never from the file system. Module scripts do not load over `file://`, so neither Turbo nor the site script runs.
</links_and_urls>

<shared_kit>
The developer's shared base (a base stylesheet, a small shared script) lives in `kit/` inside each site's repo, as a copy.

- Never link to a shared folder outside the repo root (`../_kit/kit.css`). It works on the developer's machine and returns 404 when deployed, because the host builds from the repo alone.
- Updating the kit in one site is a deliberate change to that site: copy the new files in, bump the `?v=` on their URLs, run the suite.
- Kit URLs follow the same head rules: root-absolute, `?v=`, `data-turbo-track="reload"`.
</shared_kit>

<cache_busting>
Browsers keep CSS and JS between visits. A changed file under an unchanged URL can leave a returning visitor with new HTML and old styles.

- Every local CSS and JS URL carries a version query: `/css/site.css?v=3`.
- No-CMS site: when a CSS or JS file changes, raise its number in the head block of every page, in the same commit. The number must match on all pages.
- CMS site: `tools/build.mjs` replaces each `?v=` value with a hash of the file's content, so the source value never needs bumping.
- `data-turbo-track="reload"` makes a visitor who already has the site open get a full reload on their next navigation after a deploy, instead of new HTML with the old script still in memory.
- If `js/site.js` imports other modules, those imports need versioned URLs too. Prefer a single module file.
</cache_busting>

<adding_a_page>
1. Copy an existing page, so the head block and shared header and footer are identical.
2. Give it one `<h1>` and a `<title>`.
3. Add its link to the navigation on every page, including `404.html`.
4. Add it to `pages` in `tests/site.js`, with its `linksTo`, and add it to the `linksTo` of every page that now links to it.
5. A new top-level folder or root file on a no-CMS site also needs a line under `artifacts.files` in `amplify.yml`; on a CMS site it needs an entry in `PUBLISH_DIRS` or `PUBLISH_FILES` in `tools/build.mjs`.
6. Run the suite and the HTML check.
</adding_a_page>

<do_not_add>
- A framework, a bundler, a CSS preprocessor, or TypeScript. Tests and tools are JavaScript so that nothing in the repo is compiled.
- A build step on a no-CMS site. If a requirement seems to need one, stop and ask.
- Client-side fetching of page content. Search engines and link previews must see the text in the HTML.
- An API of the site's own. The project declares `api_contract: { kind: none }` in `kitt.yml`. A form may post to an external endpoint (see `forms.md`); that endpoint is an external service, not part of this repo.
</do_not_add>
