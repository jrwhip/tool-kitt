// Site behaviour. Plain ES module, loaded once in <head>.
//
// Turbo Drive swaps the <body> on every visit and keeps this module alive, so:
//   1. Listeners are registered once, here, on `document` (delegated). Never
//      attach listeners to elements in the page: the next visit replaces them.
//   2. Per-page setup runs on `turbo:load`, which fires on the first load and
//      after every visit, including when Turbo restores a cached page. Setup
//      must give the same result when it runs twice on the same DOM.
//   3. Anything a visitor changed that should not be frozen into Turbo's page
//      cache is undone on `turbo:before-cache`.
// `DOMContentLoaded` and `load` fire only on the first page load; do not use them.

// Per-page setup --------------------------------------------------------------

function markCurrentNavLink() {
  const here = location.pathname.replace(/(\.html|\/)$/, '') || '/';
  for (const link of document.querySelectorAll('nav a[href]')) {
    const target = new URL(link.href).pathname.replace(/(\.html|\/)$/, '') || '/';
    if (target === here) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
}

document.addEventListener('turbo:load', () => {
  markCurrentNavLink();
});

// Forms that post to an external endpoint ----------------------------------------
//
// Markup: <form action="https://…" method="post" data-turbo="false" data-fetch-form
//               data-success="…" data-failure="…"> … <p role="status" data-form-status></p>
// The endpoint must allow this site's origin (CORS) and answer 2xx on success.
// Adjust `body` if the endpoint expects JSON instead of form data.

function showStatus(form, state, message) {
  const status = form.querySelector('[data-form-status]');
  if (!status) return;
  status.dataset.state = state;
  status.textContent = message;
}

document.addEventListener('submit', async (event) => {
  const form = event.target;
  if (!(form instanceof HTMLFormElement) || !form.hasAttribute('data-fetch-form')) return;
  event.preventDefault();

  const button = form.querySelector('[type="submit"]');
  if (button) button.disabled = true;
  showStatus(form, 'sending', 'Sending…');

  try {
    const response = await fetch(form.action, {
      method: 'POST',
      body: new FormData(form),
      headers: { Accept: 'application/json' },
    });
    if (!response.ok) throw new Error(`Form endpoint answered ${response.status}`);
    form.reset();
    showStatus(form, 'sent', form.dataset.success || 'Sent.');
  } catch {
    // Expected outcome (network down, endpoint error): tell the visitor what to do next.
    showStatus(form, 'error', form.dataset.failure || 'Could not send. Please try again.');
  } finally {
    if (button) button.disabled = false;
  }
});

// Teardown before Turbo caches the page -------------------------------------------

document.addEventListener('turbo:before-cache', () => {
  for (const status of document.querySelectorAll('[data-form-status]')) {
    status.textContent = '';
    delete status.dataset.state;
  }
});
