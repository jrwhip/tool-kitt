<overview>
Tests are a Playwright suite (`@playwright/test` 1.65.2) written in JavaScript. There are no unit tests, because there is no application logic to unit test: the product is pages, and the tests check pages. The suite starts its own server, builds a CMS site first, and tests what would be deployed.

Coverage on this stack is counted, not measured as a percentage: every page, every navigation path between pages, and every form is covered by a named test. The page inventory in `tests/site.js` is the list those counts come from.
</overview>

<commands>
| Purpose | Command |
|---|---|
| Install | `npm install`, then `npx playwright install chromium` |
| Full suite | `npx playwright test --grep-invert @visual` |
| One file | `npx playwright test tests/forms.spec.js` |
| Serve-and-load check | `npx playwright test tests/pages.spec.js --grep "loads directly"` |
| Visual comparisons | `npx playwright test --grep @visual` |
| List tests without running | `npx playwright test --list` |
| Against a deployed branch | `BASE_URL=https://<branch>.<app-id>.amplifyapp.com npx playwright test --grep-invert @visual` |
| HTML check | `npx html-validate --config htmlvalidate.json "*.html"` (CMS site: add `dist` after a build) |

The normal suite excludes `@visual` on purpose: visual baselines are tied to one platform, and a missing baseline must not fail an unrelated change.
</commands>

<configuration>
`playwright.config.js` at the repo root:

- `webServer.command` is `node tools/serve.mjs --port 4173` for a no-CMS site and `node tools/build.mjs && node tools/serve.mjs --root dist --port 4173` when a `content/` folder exists. The suite always tests the deployable output.
- `reuseExistingServer` is `false`, so a CMS site is rebuilt before every run. The development server uses a different port (8080) and can stay running.
- `use.baseURL` lets tests call `page.goto('/about')`.
- `BASE_URL` in the environment replaces the local server with a site that is already running.
- One project, `chromium`. Add browsers only when a site has a browser-specific requirement; every added project multiplies run time and visual baselines.
- `package.json` has `"type": "module"`, so specs and config are ES modules with no compile step.
</configuration>

<page_inventory>
`tests/site.js` exports `pages`, the list every spec is driven by:

```js
export const pages = [
  { path: '/', title: /\S/, linksTo: ['/about'] },
  { path: '/about', title: /^About \| /, linksTo: ['/'] },
];
```

- `path`: the clean URL.
- `title`: text or pattern the `<title>` must match. Match the part the developer wrote. On a CMS site the business name is owner-editable; a test that pins it fails the day the owner renames the business.
- `linksTo`: every other listed page this page links to. Each entry is one navigation path.

The inventory cannot silently drift. `tests/pages.spec.js` fails when a published `.html` page is not listed, when a listed page has no file, and when a page's actual links differ from its `linksTo`. Update the inventory in the same change that adds, removes or relinks a page.
</page_inventory>

<standard_checks>
`tests/pages.spec.js` runs these for every entry in `pages`. They are the floor for every site; do not delete or weaken one to make a change pass.

| Named test | What it proves |
|---|---|
| the page list matches the published pages | the inventory is complete |
| loads directly without errors | status 200, title, one `<h1>`, `lang`, no console error, no uncaught exception, no 4xx or 5xx response |
| internal links and assets resolve | every same-origin `href`, `src` and `srcset` URL on the page answers 2xx |
| links to exactly the pages listed in linksTo | the declared navigation paths are the real ones |
| navigates to `<target>` by Turbo without errors | one per navigation path: the target works when Turbo swaps it in, and the navigation was a Turbo visit, not a full reload |
| still works after leaving and coming back | the page restored from Turbo's cache is intact and per-page setup is idempotent |
| loads scripts and styles in the head, versioned and tracked | Turbo present, no body scripts, every local CSS and JS URL root-absolute with `?v=` and `data-turbo-track="reload"` |
| a missing page answers 404 with the site 404 page, at any depth | status 404, the 404 page renders, and its assets load from a nested path |

External links are not requested. A test that depends on someone else's server fails for reasons the change did not cause.
</standard_checks>

<turbo_specific_cases>
A page that passes a direct load can still be broken for most visitors, who arrive by navigation. Three failure shapes, each with its check:

1. **Works on direct load, dead after navigation.** Cause: code on `DOMContentLoaded`, or a listener bound to an element. Check: the Turbo navigation test, plus an assertion on the behaviour itself after `turboVisit`. For any interactive feature, write its test to arrive by `turboVisit` from another page, not by `page.goto`.
2. **Doubles up after back.** Cause: setup that appends or toggles. Check: in "still works after leaving and coming back", assert the result of this site's setup has the expected count. The starter asserts exactly one current nav link; replace that line with whatever this site's setup does.
3. **Every navigation is a full reload.** Cause: tracked head tags differ between pages. Check: `turboVisit` throws "reached by a full page load, not a Turbo visit".

`turboVisit(page, target)` in `tests/site.js` clicks a link to the target when the page has one, otherwise calls `Turbo.visit`, then proves the document survived. Use it for every in-site navigation in a test; `page.goto` always does a full load and proves nothing about Turbo.

`watchForProblems(page)` collects console errors, uncaught exceptions and error responses. Call it before the first navigation and assert the list is empty at the end.
</turbo_specific_cases>

<forms>
One `test.describe` block per form in `tests/forms.spec.js`, with the four named tests listed in `forms.md`. Answer the external endpoint with `page.route`; never send a real submission. Include `access-control-allow-origin` in the fulfilled response's headers.
</forms>

<accessibility>
`tests/a11y.spec.js` runs axe (`@axe-core/playwright` 4.14.1) on every listed page with the WCAG 2.1 A and AA rule tags and expects no violations:

```js
const results = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze();
expect(results.violations.map((violation) => `${violation.id}: ${violation.help}`)).toEqual([]);
```

axe finds what a machine can detect: contrast, missing names and labels, landmark and heading structure. It does not judge keyboard order, focus visibility in context, or whether link text makes sense. State that limit when reporting; do not report "accessible" on the strength of axe alone.
</accessibility>

<visual_tests>
Use visual comparison when a site must keep an exact appearance: a rebuild of an existing site, or a design the owner signed off. A site without that requirement can delete `tests/visual.spec.js`.

- Tests are tagged `@visual` and run with `npx playwright test --grep @visual`. That command is the value of `specs.visual_check` in `kitt.yml` when the project declares a design spec.
- `tests/visual.spec.js` takes one full-page screenshot per listed page per viewport in `viewports` (`tests/site.js`): 390x844 and 1280x800 by default. Fixed viewports make baselines comparable.
- `toHaveScreenshot` defaults: animations disabled, `threshold` 0.2. Options worth knowing: `mask` (hide a region that legitimately changes, such as a map embed), `maxDiffPixels`, `maxDiffPixelRatio`, `stylePath`.
- Baselines are stored at `tests/visual.spec.js-snapshots/<name>-<project>-<platform>.png` and committed. macOS (`-darwin`) and Linux (`-linux`) baselines are separate files; a baseline made on one is not used on the other.
- For baselines that match CI, generate them in the Playwright Docker image for the pinned version: `mcr.microsoft.com/playwright:v1.65.2-noble`.

**Baseline policy.**
- Only a person approves and commits a baseline. An agent may generate candidates and must list them for review.
- A first run with no baseline fails and writes the screenshot as the new baseline file. The second run then passes against it. That pass means nothing: the screenshot was compared with itself. Never treat it as verification, and never commit those files without the operator looking at each image.
- `--update-snapshots` overwrites baselines with whatever the page looks like now. Run it only after the operator has agreed the appearance should change, and list every file it changed.
- Do not raise `threshold` or add `maxDiffPixels` to make a failing comparison pass. A diff is a finding for the operator.
- On a CMS site, baselines include the content. An owner edit changes the page and the baseline is then out of date; refresh baselines with the operator after content changes, or mask owner-edited regions.
</visual_tests>

<static_analysis>
The static-analysis check is `html-validate` 11.27.0 (needs Node 22.22+ or 24.8+): `npx html-validate --config htmlvalidate.json "*.html"`. It reports invalid nesting, duplicate ids, missing required attributes, inputs without types, and similar faults that browsers silently repair.

- `htmlvalidate.json` extends the `html-validate:recommended` preset and turns off `tel-non-breaking`, because phone numbers are owner-edited text.
- On a CMS site also validate the output: `node tools/build.mjs && npx html-validate --config htmlvalidate.json dist`.
- Turn a rule off in `htmlvalidate.json` only with a reason recorded in the tester spec. Do not scatter inline disable comments through the pages.
</static_analysis>

<recording_coverage>
After the suite and the HTML check pass, count from the inventory and the test list:

- pages: entries in `pages` that have their direct-load test, over entries in `pages`
- paths: `linksTo` entries that have their Turbo navigation test, over all `linksTo` entries
- forms: forms that have their four tests, over forms on the site

Record them as `pages 2/2 / paths 2/2 / forms 1/1 / static_analysis: PASS / gate: PASS`. `npx playwright test --list` prints every test name and is how anyone can recount. Never record a count without running the suite.
</recording_coverage>
