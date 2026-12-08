<overview>
Some sites let a non-technical owner edit their own content: hours, address, phone, service descriptions, photos. Those sites use Sveltia CMS (GA since v5.0.0, MIT, a rewrite compatible with most Netlify/Decap CMS configuration). Docs: `https://sveltiacms.app/docs`; every docs page is also available as Markdown by appending `.md` to its URL, and `https://sveltiacms.app/llms.txt` indexes them. Read the docs page for any config key before using one not shown here.

How the pieces fit:

1. The owner opens `/admin/` on the site, signs in, edits a form, and saves.
2. Sveltia commits the change to a data file in the repo (`content/site.json`). It never edits an HTML page.
3. The commit triggers an Amplify build. The build runs `node tools/build.mjs`, which writes the content into the pages and outputs `dist/`.
4. Amplify deploys `dist/`. The visitor, the search engine and the link preview all receive HTML with the real text in it.

Content is rendered at build time, never fetched by the browser. Many crawlers and all link previews do not run JavaScript, and Sveltia's own documentation says to render at build time when search matters.
</overview>

<files>
| File | Purpose |
|---|---|
| `admin/index.html` | Loads the CMS. Served at `/admin/`. |
| `admin/config.yml` | Declares the backend, the media folder, and every field the owner can edit. |
| `content/site.json` | The content. One JSON file per group of settings; `content/<name>.json` is addressed as `<name>` in slots. |
| `tools/build.mjs` | Reads `content/*.json`, copies the published files to `dist/`, fills the slots, stamps asset versions. |
| `img/uploads/` | Where the CMS stores images the owner uploads. |

Content files are JSON because the build script parses them with nothing but Node. Do not switch a content file to YAML or Markdown front matter without adding a parser on purpose; the starter script will not read it.
</files>

<admin_page>
`admin/index.html` is a static page with one script tag:

```html
<script src="https://unpkg.com/@sveltia/cms/dist/sveltia-cms.js"></script>
```

Sveltia's documentation is specific about this tag: no version in the URL, no `type="module"`, no stylesheet link. Do not "fix" any of the three. The admin page does not load Turbo or the site's scripts. Keep `<meta name="robots" content="noindex">` on it.
</admin_page>

<config>
`admin/config.yml` starts with the schema comment, which gives editors validation and completion:

```yaml
# yaml-language-server: $schema=https://unpkg.com/@sveltia/cms/schema/sveltia-cms.json
backend:
  name: github            # or gitlab
  repo: owner/repo
  branch: main
  auth_type: additions
  base_url: https://sveltia-cms-additions.example.workers.dev

media_folder: /img/uploads
public_folder: /img/uploads

singletons:
  - name: site
    label: Business details
    file: content/site.json
    fields:
      - { name: name, label: Business name }
      - { name: description, label: Short description, widget: text }
      - name: hours
        label: Opening hours
        widget: list
        fields:
          - { name: days, label: Days }
          - { name: time, label: Hours }
```

- `singletons` is the right collection type for a handful of fixed data files: each appears directly in the CMS sidebar. Use a file collection (`collections` with `files`) when there are many similar files.
- The file format follows the extension, so `content/site.json` is written as JSON.
- A `list` with `fields` is saved as an array of objects. A `list` with no `field`, `fields` or `types` is saved as an array of strings, one single-line input per item.
- An `object` field with `fields` is saved as a nested object, addressed with dots in slots (`site.address.street`).
- `media_folder` is where uploads land in the repo; `public_folder` is the URL path written into the content. On this stack both are `/img/uploads`, because the folder is served as it sits.
- Sveltia saves a value for every field, including empty ones (an empty string, an empty array, or `null`). Do not turn on `omit_empty_optional_fields`: a missing key fails the build.
- The default publish mode commits each save straight to the configured branch. `publish_mode: editorial_workflow` adds drafts and review through pull requests; use it only when an owner asks for a review step.
- The backend's default sign-in service is Netlify's. A site on any other host must configure sign-in; on this stack that is Sveltia CMS Additions, below.
</config>

<slot_syntax>
A slot marks where a content value goes in a page. Source pages stay valid HTML and keep a default value in every slot, so a page opened without building still shows sensible content.

**Text slot.** `data-cms-text` replaces the text inside the element.

```html
<h1 data-cms-text="{site.tagline}">Bread and pastries baked every morning.</h1>
<title data-cms-text="About | {site.name}">About | Example Bakery</title>
```

The element must contain text only, with no child elements. The build stops if it finds a tag inside.

**Attribute slot.** `data-cms-<attribute>` replaces the value of that attribute on the same element.

```html
<a href="tel:5550100100" data-cms-href="tel:{site.phone|tel}" data-cms-text="{site.phone}">(555) 010-0100</a>
<meta name="description" content="Default description." data-cms-content="{site.description}">
<img src="/img/front.jpg" alt="Shop front" data-cms-src="{site.photo}" data-cms-alt="{site.photo_alt}">
```

The attribute must already be present with a default. One element can carry a text slot and several attribute slots.

**List slot.** A pair of comments repeats the markup between them once per item.

```html
<ul>
  <!--cms-each:site.hours-->
  <li><span data-cms-text="{days}">Monday to Friday</span>: <span data-cms-text="{time}">7am to 5pm</span></li>
  <!--/cms-each-->
</ul>
```

- Put exactly one item's markup between the markers. It is both the template and the default shown unbuilt.
- Inside the markers, keys are relative to the item: `{days}`, not `{site.hours.days}`. `{.}` is the item itself, for a list of strings. Keys outside the item are not reachable from inside.
- Lists nest: an inner `<!--cms-each:items-->` iterates a list field of the current item.
- An empty list renders nothing. Design the surrounding markup so an empty list does not leave a heading with nothing under it, or make the list required in the CMS.

**Slot values.** A slot value is literal text with one or more `{key}` placeholders: `"About | {site.name}"`, `"mailto:{site.email}"`, `"{site.address.street}, {site.address.city}"`. A value with no placeholder is an error.

**Filters.** `{key|tel}` keeps digits and a leading `+`, for `tel:` links, so the owner edits one phone field. `{key|urlencode}` encodes a value for use inside a URL.

**Escaping.** Every value is HTML-escaped: `&`, `<` and `>` in text, plus quotes in attributes. Content can never inject markup. There is no raw-HTML slot; long formatted text is modelled as a list of paragraphs.

**Why this design.** The script has no HTML parser. Text and attribute slots only need the start tag, which is tokenised attribute by attribute, so a `>` inside a quoted value is safe. A text slot never has to find a matching end tag among nested elements, because nested elements are not allowed. Lists use explicit comment markers because finding the end of a repeated element by counting tags is exactly what breaks without a parser. `<script>` and `<style>` bodies are skipped.

**Limits.**
- A comment cannot be used inside `<title>` or `<textarea>`, so list markers do not work there.
- Slots inside `<script>` are not filled, which includes JSON-LD structured data. Adding that is a deliberate extension of the script.
- Any comment starting with `cms-` is treated as a marker. An unknown one stops the build.
</slot_syntax>

<the_build>
`node tools/build.mjs` does five things, in order.

1. Reads every `content/*.json`.
2. Empties `dist/` and copies the published files into it: root `*.html`, plus the folders and files named in `PUBLISH_DIRS` and `PUBLISH_FILES` at the top of the script. Tests, tools, content, specs and `package.json` are not published.
3. Fills the slots in every `.html` file under `dist/`, except under `admin/` and `vendor/`.
4. Replaces the `?v=` value of local CSS and JS URLs in `<link href>` and `<script src>` with a hash of the file.
5. Checks the result and exits non-zero, listing every problem with file and line, when:
   - a slot names a key the content does not have;
   - a content key is not used by any slot (keys starting with `_` are exempt);
   - a slot value has no `{key}`, names an unknown filter, or resolves to a list or object;
   - a text slot's element has child elements, or an attribute slot's attribute is missing;
   - a list marker is unclosed or unmatched, or a referenced CSS or JS file does not exist.

A failed build deletes `dist/`, so a half-rendered site cannot be deployed.

Both directions of the key check matter. A slot with no key means a page would show stale default text forever. A key with no slot means the owner can edit a field that changes nothing on the site.
</the_build>

<changing_the_content_model>
A field exists in three places. Change all three in one commit, then run the build.

1. The field in `admin/config.yml`.
2. The key, with a real value, in the content file.
3. A slot in at least one page.

Removing a field is the same three edits in reverse. Renaming a key is a removal plus an addition; the build tells you which slots still use the old name.
</changing_the_content_model>

<sign_in>
Owners sign in with a username and password, with no Git account, through Sveltia CMS Additions: a free, MIT-licensed service the developer hosts once on a Cloudflare Worker (Workers Free plan) and reuses for all their sites. Docs: `https://sveltiacms.app/docs/additions` and `/docs/additions/setup`, `/docs/additions/users`.

**Once, for the developer**
1. Deploy the Worker with the Deploy button in the setup guide. It asks for one value, `ADMIN_SECRET` (at least 32 characters; `openssl rand -base64 32`). Store it in a password manager.
2. In the Cloudflare dashboard, turn on the Worker's production URL if it is off.

**For each site**
1. Set `auth_type: additions` and `base_url` in `admin/config.yml`. `base_url` is required with `auth_type: additions`.
   - The first site set up on the Worker is the default tenant and uses the Worker's root URL.
   - Each further site is a tenant. Add it in the default tenant's setup wizard under "Manage Other Sites", with an ID of lowercase letters, digits and hyphens. Its `base_url` is the Worker URL followed by `/t/<ID>`. The ID cannot be changed later.
2. Deploy the site, open its `/admin/`, choose "Use Admin Secret", and run the setup wizard. It creates the site's first admin account, adds the site's domain to the allowed domains, and connects the Git host.
   - GitHub: the wizard creates a GitHub App. Install it on "Only select repositories" with just this site's repo.
   - GitLab: create two access tokens first, as the setup guide describes (an editor token with the Developer role and `api` scope, a viewer token with the Reporter role and `read_api` and `self_rotate` scopes), and allow Developers to push to the default branch.
3. In the CMS, open Administration and add the owner as a user with the `editor` role. The CMS shows a username and a temporary password once; the owner chooses their own password (12 characters or more) on first sign-in.

**Facts to plan around**
- Roles are `admin`, `editor`, `viewer`, and they apply to the whole repository. An editor can change any file the CMS config exposes; the config is the boundary, so expose only content.
- Only domains on the allowed list can use the service. Add `localhost` to try the hosted sign-in locally, and add an Amplify branch domain if owners will use the CMS on a preview branch.
- Tenants on one Worker share the admin secret and the Free plan's allowances. To separate clients at the Cloudflare account level, deploy one Worker per client instead.
- Sign-in by emailed link exists but needs the Worker configured to send email. Username and password works with no extra setup.
</sign_in>

<local_editing>
The developer can run the CMS against the local checkout with no sign-in and no proxy server.

1. `node tools/serve.mjs`
2. In a Chromium-based browser (Chrome, Edge; Brave needs a flag), open `http://localhost:8080/admin/index.html`. Use the full path including `index.html`.
3. Choose "Work with Local Repository" and select the repo root.
4. Edit and save. The CMS writes to the local `content/` files.
5. Run `node tools/build.mjs`, then `node tools/serve.mjs --root dist` to see the result. Commit with Git as usual.

This does not work in Firefox or Safari; it relies on the File System Access API.
</local_editing>

<deploys_and_owner_edits>
- Every save is a Git commit, and every commit to the connected branch starts an Amplify build. The change is live when the build finishes.
- Amplify Hosting's atomic deployments update the site only after the entire deployment finishes. That should leave the previous deployment live when a build fails; confirm on first deploy. The owner sees no change either way, so the developer needs to hear about failed builds: set up Build notifications for the app (Amplify console, Hosting, Build notifications), which email a build success or failure for all branches or a chosen one.
- Sveltia's `skip_ci` option adds `[skip ci]` to commit messages. Amplify Hosting's own skip marker is `[skip-cd]`, so by the two sets of documentation `skip_ci` does not stop Amplify builds. Do not rely on it; confirm on first deploy if build minutes matter.
- An owner cannot break the build by editing text: values are escaped and the slots do not move. They can empty a list or clear a field. Mark fields `required` in the config when an empty value would leave a broken page (a phone link, an image).
- If the site sets a Content-Security-Policy header, the admin page needs Sveltia's policy from `https://sveltiacms.app/docs/security`: scripts from `https://unpkg.com`, fonts from `https://cdn.jsdelivr.net`, connections to the Git host's API and to the Additions Worker. A site with no CSP header needs nothing.
</deploys_and_owner_edits>

<writing_for_the_owner>
The CMS form is the owner's whole experience of the site's internals. Write it for them.

- Label fields in the owner's words: "Phone number", "Opening hours", not `phone_e164` or "Hours list".
- Add a `hint` where a value has a rule: "One or two sentences. Search engines show this under the site name."
- Expose content that changes: hours, contact details, prices, descriptions, photos. Do not expose layout, navigation, or anything whose wrong value breaks a page.
- One field per fact. The owner edits one phone number; filters derive the `tel:` link.
- Give the owner three sentences, not a manual: where to sign in (`/admin/` on their site), that a saved change appears on the site once it has rebuilt (time one real edit after the first deploy and tell them the number), and that every change is recorded and can be undone by the developer.
</writing_for_the_owner>
