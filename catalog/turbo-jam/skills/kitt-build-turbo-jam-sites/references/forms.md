<overview>
A static host cannot receive a form. Every form on a Turbo JAM site posts to an endpoint outside the repo: a form service, or a small function URL the developer runs. That endpoint is an external service. It is listed in the coder spec's external endpoints table and is not an API this project owns; the project still declares `api_contract: { kind: none }`.

A requirement that asks this repo to implement the receiving endpoint is outside the stack. Stop and ask.
</overview>

<how_turbo_treats_forms>
- Turbo intercepts a form only when its action is same-origin and visitable. A form whose action is another origin is left to the browser.
- A Turbo-handled non-GET submission must be answered with a 303 redirect. Turbo follows it and renders the destination.
- A 200 with no redirect raises the console error "Form responses must redirect to another location" and the page does not change. The visitor sees nothing happen.
- 4xx and 5xx responses are rendered as pages.
- A GET form (a search box) submits as a normal Turbo visit and needs no special handling, provided the target page exists.

A form can become same-origin without anyone noticing: an Amplify rewrite that proxies `/api/contact` to a function URL makes the action same-origin, Turbo starts intercepting it, and a function that answers 200 now fails silently.
</how_turbo_treats_forms>

<the_standard_form>
Use this pattern for every form unless the endpoint is known to answer with a 303 redirect.

```html
<form action="https://forms.example.com/submit" method="post" data-turbo="false" data-fetch-form
      data-success="Thanks. Your message was sent."
      data-failure="Your message could not be sent. Please email or call us instead.">
  <label for="contact-name">Name</label>
  <input id="contact-name" name="name" type="text" autocomplete="name" required>
  …
  <button type="submit">Send</button>
  <p role="status" data-form-status></p>
</form>
```

- `data-turbo="false"` keeps Turbo out whatever the action's origin is, now or later.
- `data-fetch-form` hands the form to the delegated `submit` listener in `js/site.js`. The listener posts the form with `fetch`, disables the button while sending, and writes the result into the `[data-form-status]` element.
- Success and failure are both shown in the page. The failure message tells the visitor what to do instead (email, phone).
- `role="status"` makes screen readers announce the result.
- Use native validation (`required`, `type="email"`). The browser blocks the submit and focuses the first invalid field before the listener runs.
- The status message is cleared on `turbo:before-cache`, so a visitor who comes back to the page does not see an old "sent" message.

The working version is in `starter/about.html` and `starter/js/site.js`.
</the_standard_form>

<endpoint_requirements>
Check these with the endpoint's own documentation before wiring a form.

- CORS: a `fetch` from the site's origin needs the endpoint to allow that origin. Allow the production domain and the Amplify branch domains used for previews.
- Body format: the starter sends `FormData`. If the endpoint expects JSON, change the `body` and add a `Content-Type` header in the listener. A JSON `Content-Type` triggers a preflight request, which the endpoint must also answer.
- Status codes: the listener treats any 2xx as success and everything else as failure.
- Spam: most form services have their own protection (honeypot field, challenge). Use the service's mechanism; do not invent one.
- Without JavaScript the browser posts the form normally and shows whatever the endpoint returns. If the endpoint supports a redirect-after-submit URL, point it at a thank-you page of the site.
</endpoint_requirements>

<when_the_endpoint_redirects>
If the endpoint answers every submission with a 303 redirect to a page of the site, the form can be a plain form with no listener:

- Other origin: omit `data-fetch-form`. Keep `data-turbo="false"` for clarity. The browser submits, follows the redirect, and loads the thank-you page in full.
- Same origin (proxied through an Amplify rewrite): Turbo may handle it. Remove `data-turbo="false"` only after confirming the 303 with `curl -i -X POST`.
</when_the_endpoint_redirects>

<recording_the_endpoint>
Add a row to the external endpoints table in the coder spec for every form: the form's page, the endpoint URL, who operates it, the request format, and the success response. The auditor reads that table to tell an external service from an API that has crept into the project.
</recording_the_endpoint>

<testing_forms>
Every form has a block in `tests/forms.spec.js`. Tests never send a real submission: they answer the endpoint with `page.route`.

Each form needs these named tests:
1. Success is reported in the page, reached by Turbo navigation from another page (proves the delegated listener survives navigation).
2. Failure is reported in the page and the visitor's input is kept.
3. No request is sent while a required field is empty.
4. A success message is gone when the page is restored from the Turbo cache.

A fulfilled cross-origin response needs an `access-control-allow-origin` header in the `route.fulfill` call, or the browser rejects it and the test sees a failure.
</testing_forms>
