<overview>
This is the procedure for replacing an existing site built with a framework (Angular, React, Vue) or a site builder with a Turbo JAM site that looks the same. The owner must not be able to tell the difference by looking. The order of the steps is the method: capture the old appearance first, port the styles untouched, compare, and only then clean up.

Do not improve anything during a rebuild. Design changes, copy changes and accessibility fixes are separate requirements for after cutover. Record what you notice and leave it.
</overview>

<step_1_inventory>
List every URL the old site serves, before writing code.

- Sources: the framework's route table, the sitemap, the navigation, and a crawl of the live site. Use more than one; route tables miss static files and sitemaps miss unlinked pages.
- For each URL record: the path, what it shows, whether it has a form, and whether anything on it is loaded from an API at run time.
- Decide the new path for each. Keep paths identical wherever possible. A path that must change gets a 301 rule at cutover (see `amplify-hosting.md`).
- Routes with parameters (`/services/:slug`) become one page per value, or one page with a list. Decide with the operator.

Stop and ask the operator if a page reads from an API the owner controls (a booking system, a product catalogue). A Turbo JAM project declares no API of its own, and rendering live data is outside this procedure.
</step_1_inventory>

<step_2_capture_baselines>
Capture screenshots of the old site, at fixed viewports, before the new site exists. They are the definition of done.

1. Set up the new repo from the starter and fill `pages` in `tests/site.js` from the inventory. Keep the `viewports` fixed for the whole rebuild.
2. Point the visual suite at the old site and write the baselines:
   `BASE_URL=https://old-site.example npx playwright test --grep @visual --update-snapshots`
3. Look at every image. A framework site may need settling before the screenshot: wait for a known element, wait for fonts, close a cookie banner. Add those waits to the visual spec and capture again until each image shows the complete page.
4. Hand the images to the operator. They are screenshots of the site as it stands, and the operator approves and commits them like any other baseline.
5. Regions that change on their own (a map embed, a date, a carousel) are masked with the `mask` option, in the spec, with a comment saying why. Agree each mask with the operator.

Capture on the platform the comparison will run on. A baseline made on macOS is not used on Linux.
</step_2_capture_baselines>

<step_3_port_styles_untouched>
Take the old site's compiled CSS, the files the browser actually downloads, and put them in `css/` unchanged.

- Get them from the old site's production build output or from the live site's network requests. Not from the source: Sass, CSS modules and component styles do not match what ships.
- Do not rename classes, remove unused rules, reorder files, or reformat. Any of those can change the cascade, and the comparison in step 6 cannot tell you which edit did it.
- Keep the same load order as the old page's `<head>`.
- Copy fonts and images the CSS references into the repo and fix only their URLs, to root-absolute paths.
- Fonts loaded from a third-party service stay as they are for now.
</step_3_port_styles_untouched>

<step_4_port_markup>
Start each page from the old site's rendered DOM, not its templates.

- Open the old page in a browser, let it finish rendering, and save the DOM as HTML (the Elements panel's outer HTML of `<html>`, or `page.content()` in Playwright).
- This matters because compiled CSS selects on generated names. Angular's scoped styles select on attributes such as `_ngcontent-…` and `_nghost-…` that exist only in rendered output. CSS modules and styled-component libraries select on hashed class names. Keep every one of those attributes and classes exactly; the untouched CSS depends on them.
- Remove what only the framework needed: its script bundles, hydration and state blobs, router outlets with no content, framework comment nodes.
- Replace the head's asset tags with the stack's head block (see `site-structure.md`) and add the ported CSS files to it, versioned and tracked.
- Shared header and footer markup is repeated in every page. That is the stack's design; do not introduce an include mechanism.
</step_4_port_markup>

<step_5_replace_behaviour>
Re-implement only the behaviour the old site had, as small delegated handlers in `js/site.js`.

| Old | New |
|---|---|
| Router links | plain `<a href="/path">`; Turbo makes navigation fast |
| Route guards, redirects | 301 rules, or nothing |
| Framework forms and validation | the standard form in `forms.md`: native validation, `fetch` handler, in-page status |
| Component state (menus, tabs, accordions) | native elements first (`<details>`, `<dialog>`), then a delegated `click` handler that sets an attribute |
| Data fetched at run time for static content | text in the HTML, or CMS content rendered at build time |
| Animation libraries | CSS transitions already in the compiled CSS, usually |

Each handler follows the JavaScript rules in `site-structure.md`. Each form's endpoint goes in the coder spec's external endpoints table. If the old form posted to a backend that is being retired with the old site, the form needs a new endpoint: raise it with the operator early, because it is the one part of a rebuild that is not just porting.
</step_5_replace_behaviour>

<step_6_compare>
Run the new site against the old baselines: `npx playwright test --grep @visual`.

- Work through failures page by page using the diff images in `test-results/`.
- Usual causes, most likely first: a stylesheet missing or loaded in a different order; a generated attribute or class dropped from the markup; a font that has not loaded; an image with different dimensions; content that differs from the capture.
- Fix the new site. Do not update a baseline and do not loosen a threshold to get a pass. A difference that cannot be removed goes to the operator, who decides whether to accept it.
- Run the full standard suite as well. A rebuild must pass every check a new site passes.
</step_6_compare>

<step_7_clean_up_separately>
Only after every comparison passes: remove unused CSS, rename generated classes, merge files. One kind of change per commit, with the visual suite run after each. A clean-up that changes a screenshot is reverted, not re-baselined.

Clean-up is optional. A rebuilt site that is visually identical and passes the suite is done.
</step_7_clean_up_separately>

<step_8_cut_over_by_branch>
The live site stays untouched until the owner has approved the new one.

1. Do the whole rebuild on a branch. Connect that branch in the Amplify console so it has its own URL.
2. Run the suite against the branch URL with `BASE_URL`, and send the URL to the owner.
3. Do not add redirect rules during review if the old site is served by the same Amplify app: rules apply to every branch of the app at once.
4. At cutover, in this order: merge into the production branch (or, when the old site lives elsewhere, point the domain at the new app); add the 404 rule and any 301 rules; remove a single-page-app rewrite rule if the old site had one; run the suite against the production URL.
5. Keep the old site's branch or deployment until the owner has used the new site for an agreed period. Rolling back is then a re-merge or a domain change, not a rebuild.

Check each old URL from the inventory against production after cutover: it answers 200, or 301 to its new path. A list of old URLs and a `curl` loop is enough.
</step_8_cut_over_by_branch>
