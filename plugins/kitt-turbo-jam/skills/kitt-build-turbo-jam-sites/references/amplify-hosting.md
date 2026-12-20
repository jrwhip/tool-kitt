<overview>
Sites deploy from Git with classic AWS Amplify Hosting. Its documentation is at `https://docs.aws.amazon.com/amplify/hosting/userguide/`. The `/amplify/latest/userguide/` path documents a different, newer Amplify product that is configured with `amplify.jsonc`; nothing in this file applies to it. Its own migration guide says a static site there cannot set custom headers or serve a custom 404 page, which is why this stack stays on classic. Check which guide a page belongs to before following it.

Each site is its own Amplify app connected to its own repository (GitHub or GitLab). Every connected branch is built and deployed on push, to `https://<branch>.<app-id>.amplifyapp.com`.
</overview>

<build_settings>
A file named `amplify.yml` at the repo root overrides the build settings saved in the Amplify console. Keep build settings in the repo so they are reviewed with the code. The keys this stack uses: `version`, `frontend.phases.build.commands`, `frontend.artifacts.baseDirectory`, `frontend.artifacts.files`.

**Site without the CMS: no build.**

```yaml
version: 1
frontend:
  phases:
    build:
      commands: []
  artifacts:
    baseDirectory: /
    files:
      - '*.html'
      - 'css/**/*'
      - 'js/**/*'
      - 'img/**/*'
      - 'vendor/**/*'
      - 'kit/**/*'
      - 'robots.txt'
      - 'sitemap.xml'
      - 'favicon.ico'
```

- `artifacts.files` lists what is published. Listing folders instead of `'**/*'` keeps tests, tools, specs, `package.json` and agent instruction files off the public site. Add a line when the site gains a top-level folder or root file.
- This form has not been run against a real Amplify build. Confirm on first deploy: the build passes with an empty command list, `baseDirectory: /` is accepted, the listed files are served, and `https://<branch>.<app-id>.amplifyapp.com/package.json` answers 404. If the file list is not honoured, fall back to `'**/*'` and tell the operator what became public.

**Site with the CMS: one command.**

```yaml
version: 1
frontend:
  phases:
    build:
      commands:
        - node tools/build.mjs
  artifacts:
    baseDirectory: dist
    files:
      - '**/*'
```

- The script has no dependencies, so the build needs no `npm install` and no cache section.
- The script needs Node 18 or newer. Confirm the build image's Node version in the first build log.
- Do not run the Playwright suite in the Amplify build. It needs a browser download and belongs on the developer's machine or in CI.

`starter/amplify.yml` carries both variants; keep one.
</build_settings>

<urls_and_404>
- Clean URLs are automatic. A request for `/about` is served `about.html`. If there is no `about.html`, Amplify redirects to `/about/` and serves `about/index.html`. `/about/` serves `about/index.html`.
- `tools/serve.mjs` reproduces those rules, so links behave the same locally and deployed.
- Redirects and rewrites are JSON rules in the Amplify console (Hosting, Rewrites and redirects). They belong to the app, not to a branch.
- Add this rule so a missing path answers with the site's `404.html` and status 404, at the address that was requested. Keep it last in the list.

```json
[
  { "source": "/<*>", "status": "404-200", "target": "/404.html", "condition": null }
]
```

- Use status `404-200`, not `404`. Amplify's API reference calls `404-200` a "404 rewrite rule" and `404` a "404 redirect rule". A `404` rule answers a missing path with a `302` to `/404.html`, which then answers `200`, so the address bar changes and the missing page is never reported as missing. AWS's own "custom 404 page" example uses `404`; do not copy it.

- Never add the single-page-app rewrite (any rule that sends `/<*>` or a catch-all pattern to `/index.html` with status `200`) to a multi-page site. Every mistyped URL would answer 200 with the home page, and search engines would index the home page under every broken link.
- AWS's documentation states that Amplify Hosting adds a rewrite of unknown paths to `/index.html` to new apps by default. On first deploy, open the rule list, delete that rule, and add the 404 rule above. Until this is done, every wrong URL shows the home page.
- Old URLs that must keep working (after a rebuild, a renamed page) get a `301` rule each, placed above the 404 rule: `{ "source": "/services.html", "status": "301", "target": "/services", "condition": null }`.
- A wildcard `<*>` is only valid at the end of the source.
</urls_and_404>

<headers>
`customHttp.yml` at the repo root sets response headers. Amplify reads it on each deploy.

```yaml
customHeaders:
  - pattern: '**/*'
    headers:
      - key: X-Content-Type-Options
        value: nosniff
```

- Add the file only when the site needs headers. `starter/customHttp.yml` sets three low-risk security headers.
- After a deploy, confirm headers arrive with `curl -sI` against the branch URL. A pattern that matches nothing fails silently.
- A Content-Security-Policy header on a CMS site must allow what the admin page loads. See `content-cms.md`.
</headers>

<caching>
Amplify caches static assets at its CDN and clears that cache on every deploy, so the CDN is not where stale files come from. The browser is: a returning visitor can hold an old `site.css` under the same URL while receiving new HTML.

- The defence is the version query on every CSS and JS URL plus `data-turbo-track="reload"`. See the cache-busting section of `site-structure.md`.
- Do not set long `Cache-Control` lifetimes on CSS and JS for a no-CMS site. One forgotten `?v=` bump would pin visitors to an old file for the whole lifetime. `starter/customHttp.yml` has the long-lifetime block commented out, for CMS sites only, where the build stamps a content hash into every `?v=`.
</caching>

<branches_and_previews>
Use a branch whenever a change should be seen before it is live.

1. Push the work to a branch (`redesign`, `rebuild`).
2. In the Amplify console, connect that branch to the app. It builds and gets its own URL, `https://<branch>.<app-id>.amplifyapp.com`.
3. Send the owner that URL for review. Point the test suite at it: `BASE_URL=https://<branch>.<app-id>.amplifyapp.com npx playwright test --grep-invert @visual`.
4. The production branch and the custom domain are not touched by any of this. The custom domain is mapped to one branch in Domain management and keeps serving that branch.
5. When the owner approves, merge the branch into the production branch. The merge commit triggers the production build.
6. Disconnect the preview branch in the console when it is no longer needed.

Things that are shared between branches, and so can affect the live site while a preview is under review:

- Redirect and rewrite rules are per app. A rule added for the preview applies to production immediately. Add rules at cutover, not during review, unless they are harmless to the current site.
- `amplify.yml` is read from the branch being built, so a change to it stays on the branch until merged.
- Whether a preview branch's `customHttp.yml` can change the headers production sends is not confirmed. Change headers at cutover, or confirm with `curl -sI` against the production URL after the preview deploys.
- A CMS site's `admin/config.yml` names one `branch`. Owner edits commit to that branch. On a preview branch, either leave the CMS pointed at production or set `branch` to the preview branch on that branch only, and restore it before merging.
- To stop a branch building on every push, turn off auto build for it in the console's branch settings, or end a commit message with `[skip-cd]`.
</branches_and_previews>

<first_deploy_checklist>
Run this once per site, on the first deploy, and record the answers in the coder spec so nobody has to rediscover them.

1. The build passes and the log shows the expected commands.
2. `/`, one clean URL (`/about`) and one asset URL answer 200.
3. The default rewrite to `/index.html` is gone from the rule list, the `404-200` rule is in it, and a nonsense path answers 404 directly (no `302`) with the site's 404 page, not the home page.
4. Files that must stay private (`/package.json`, `/tests/site.js`) answer 404.
5. Headers from `customHttp.yml` are present.
6. `BASE_URL=<branch URL> npx playwright test --grep-invert @visual` passes.
7. CMS sites: an edit saved in `/admin/` triggers a build and appears on the site; note how long it takes.
</first_deploy_checklist>
