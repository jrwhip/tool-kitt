## LRN-2026-12-07-a: One page with a different asset tag makes every Turbo navigation a full reload

```meta
date: 2026-12-07
project: _seed
stack: [turbo-jam, turbo]
req: []
auditor_run: seed@turbo-jam
severity: blocker
seed: true
```

**What happened.** While verifying the Turbo JAM starter (Turbo 8.0.23), the stylesheet link on one page was changed from `/css/site.css?v=1` to `/css/site.css`, leaving the other page as it was. Both pages still loaded and looked right. Every navigation between them became a full page reload, and the suite's Turbo navigation tests failed with "reached by a full page load, not a Turbo visit".

**Why it matters.** `data-turbo-track="reload"` tells Turbo to reload when a tracked element's HTML differs between the current page and the next. A stale `?v=` on one page, an extra attribute, or a different attribute order is a difference. Nothing looks broken, so the site quietly loses Turbo and re-runs every script on every click.

**Pattern to encode.** Keep the tracked `<link>` and `<script>` tags character-for-character identical on every page, including `404.html`. Change them on all pages in one commit. Test navigation with a helper that proves the document survived, not with `page.goto`.


## LRN-2026-12-07-b: A Turbo-handled form that gets a 200 does nothing the visitor can see

```meta
date: 2026-12-07
project: _seed
stack: [turbo-jam, turbo]
req: []
auditor_run: seed@turbo-jam
severity: blocker
seed: true
```

**What happened.** A same-origin POST form with no `data-turbo="false"` was submitted under Turbo 8.0.23 and the endpoint answered 200 with an HTML body. The page did not change and the console logged "Form responses must redirect to another location". The same form answered with a 303 followed the redirect and rendered the destination.

**Why it matters.** Form services and small function URLs usually answer 200 with JSON. A form becomes same-origin, and so Turbo-handled, as soon as its action is proxied through a hosting rewrite. The visitor presses Send, sees nothing, and presses it again.

**Pattern to encode.** Put `data-turbo="false"` on every form that posts to an external endpoint and submit it with the site's own `fetch` handler that shows success and failure in the page. Let Turbo handle a form only after confirming with `curl -i -X POST` that the endpoint answers 303.


## LRN-2026-12-07-c: The first visual run writes its own baselines, so the second run passing proves nothing

```meta
date: 2026-12-07
project: _seed
stack: [turbo-jam, playwright]
req: []
auditor_run: seed@turbo-jam
severity: blocker
seed: true
```

**What happened.** Running `npx playwright test --grep @visual` (Playwright 1.65.2) with no baseline files failed every test with "A snapshot doesn't exist at …, writing actual." and wrote the PNG files into `tests/visual.spec.js-snapshots/`. Running the same command again passed.

**Why it matters.** The second run compares the page with a screenshot taken seconds earlier of the same page. An agent that reruns a failing visual test, sees green, and reports the appearance as verified has verified nothing, and has left unreviewed baselines in the working tree ready to be committed.

**Pattern to encode.** Treat files written by a first visual run as candidates. List them for the operator and do not commit them. Report a visual pass only against baselines the operator approved.


## LRN-2026-12-07-d: A message left in the page is restored from Turbo's cache

```meta
date: 2026-12-07
project: _seed
stack: [turbo-jam, turbo]
req: []
auditor_run: seed@turbo-jam
severity: warning
seed: true
```

**What happened.** With the starter's `turbo:before-cache` listener removed, a contact form's "Your message was sent" status was still displayed after the visitor navigated away and pressed back. The test "a success message is not kept in a page restored from the Turbo cache" failed.

**Why it matters.** Turbo caches the page's DOM as it is when the visitor leaves, including text and state added by scripts. On back and forward it shows that copy and fires `turbo:load` again. Status messages, open menus and expanded panels reappear, and setup that appends runs on top of its own earlier output.

**Pattern to encode.** Reset visitor-specific state in a `turbo:before-cache` listener, and make `turbo:load` setup set state, never append or toggle. Give each such behaviour a test that leaves the page with `turboVisit` and returns with `page.goBack()`.


## LRN-2026-12-07-e: Do not pin, modularise or style the Sveltia CMS script tag

```meta
date: 2026-12-07
project: _seed
stack: [turbo-jam, sveltia-cms]
req: []
auditor_run: seed@turbo-jam
severity: warning
seed: true
```

**What happened.** Sveltia CMS's Getting Started guide (v5) names three edits that agents and templates make to its admin page and asks for none of them: adding `type="module"` to the script tag, pinning a version in the unpkg URL, and adding a stylesheet `<link>` tag, which the guide traces to confusion with Static CMS.

**Why it matters.** Each looks like an improvement. The bundle is not an ES module, and the guide says the attribute can cause unexpected behaviour with the JavaScript API. Pinning is discouraged by the project as a maintenance and security burden. There is no stylesheet to link.

**Pattern to encode.** `admin/index.html` contains exactly `<script src="https://unpkg.com/@sveltia/cms/dist/sveltia-cms.js"></script>` in the body, with no version, no `type`, and no CSS link. Review any change to that tag against the current guide at `https://sveltiacms.app/docs/start.md`.


## LRN-2026-12-07-f: Sveltia skip_ci does not stop Amplify Hosting builds

```meta
date: 2026-12-07
project: _seed
stack: [turbo-jam, sveltia-cms, amplify-hosting]
req: []
auditor_run: seed@turbo-jam
severity: warning
seed: true
```

**What happened.** Sveltia CMS's `backend.skip_ci: true` adds `[skip ci]` to the commit messages of saves. Classic AWS Amplify Hosting's documented marker for skipping a build is `[skip-cd]` at the end of the commit message. The two do not match.

**Why it matters.** A developer who turns on `skip_ci` to save build minutes on a CMS site will see every owner save still start a build. This is read from the two products' documentation, not from an observed build.

**Pattern to encode.** Do not rely on `skip_ci` to limit Amplify builds. If build volume matters, confirm the behaviour on a real save first, and otherwise turn off auto build for the branch in the Amplify console.


## LRN-2026-12-07-g: Two different products are documented under the Amplify Hosting name

```meta
date: 2026-12-07
project: _seed
stack: [turbo-jam, amplify-hosting]
req: []
auditor_run: seed@turbo-jam
severity: warning
seed: true
```

**What happened.** The classic Amplify Hosting guide, which documents `amplify.yml`, `customHttp.yml` and console redirect rules, is at `docs.aws.amazon.com/amplify/hosting/userguide/`. Each of its pages carries a banner pointing to "the latest AWS Amplify" at `/amplify/latest/userguide/`, which documents a newer product configured with `amplify.jsonc`. Search results return both for the same query.

**Why it matters.** Configuration written from the wrong guide does nothing on the other product. The products differ in ways that matter here: the newer product's migration guide says a static site there cannot set custom headers or serve a custom 404 page, and that it skips builds on `[skip ci]` and does not recognise classic's `[skip-cd]`.

**Pattern to encode.** Before following an Amplify documentation page, check its URL path. Turbo JAM sites use classic Amplify Hosting: `/amplify/hosting/userguide/` only.


## LRN-2026-12-07-h: A second site on a shared Sveltia Additions Worker uses its tenant URL

```meta
date: 2026-12-07
project: _seed
stack: [turbo-jam, sveltia-cms]
req: []
auditor_run: seed@turbo-jam
severity: warning
seed: true
```

**What happened.** Sveltia CMS Additions lets one Cloudflare Worker serve several sites. Per its setup guide, the first site set up is the default tenant at the Worker's root URL, and every other site is a tenant served under `/t/<ID>`, created under "Manage Other Sites" in the default tenant's setup wizard. The tenant ID cannot be changed later.

**Why it matters.** Copying `admin/config.yml` from one of the developer's sites to the next carries the first site's `base_url` with it. Each tenant has its own users and its own connection to a repository, so the copied URL points the new site at another client's tenant.

**Pattern to encode.** When adding the CMS to a site, create its tenant first and set `backend.base_url` to the tenant URL the wizard shows. Never reuse another site's `base_url`. Choose the tenant ID deliberately; it is permanent.


## LRN-2026-12-07-i: A new Amplify Hosting app starts with a rewrite of unknown paths to the home page

```meta
date: 2026-12-07
project: _seed
stack: [turbo-jam, amplify-hosting]
req: []
auditor_run: seed@turbo-jam
severity: blocker
seed: true
```

**What happened.** AWS's guide for moving off Amplify Hosting describes the single-page-app fallback (rewrite unknown paths to `/index.html` with status 200) and states that Amplify Hosting adds this rule to new apps by default. The rule lives in the console's rewrites and redirects list, not in the repo, so nothing in a code review shows it.

**Why it matters.** On a multi-page site that rule makes every mistyped or outdated URL answer 200 with the home page. The site's `404.html` is never served, broken links go unnoticed, and search engines index the home page under wrong addresses. The local server and the test suite behave correctly, so the fault exists only on the deployed site.

**Pattern to encode.** On a site's first deploy, open the app's rewrites and redirects list, delete any rule that sends `/<*>` or a catch-all pattern to `/index.html`, and add `{"source": "/<*>", "status": "404-200", "target": "/404.html", "condition": null}` as the last rule. Status `404-200` is Amplify's 404 rewrite; plain `404` is a redirect that answers `302` to `/404.html` and then `200`. Then request a nonsense path on the deployed URL and confirm it answers 404 directly, with no redirect, and the address bar keeps the requested path.
