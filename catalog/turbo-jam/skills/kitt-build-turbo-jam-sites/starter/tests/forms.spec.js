// Form checks. One block per form on the site; this one covers the contact form.
// The endpoint is an external service, so every test answers it with page.route:
// the suite never sends a real submission.
import { test, expect } from '@playwright/test';
import { turboVisit, watchForProblems } from './site.js';

const ENDPOINT = 'https://forms.example.com/**';
const CORS = { 'access-control-allow-origin': '*' };

async function fillContactForm(page) {
  await page.getByLabel('Name', { exact: true }).fill('Test Visitor');
  await page.getByLabel('Email', { exact: true }).fill('visitor@example.com');
  await page.getByLabel('Message', { exact: true }).fill('Do you take orders for Saturday?');
}

test.describe('contact form', () => {
  test('reports success in the page, after arriving by Turbo navigation', async ({ page }) => {
    const problems = watchForProblems(page);
    let posted = null;
    await page.route(ENDPOINT, async (route) => {
      posted = route.request();
      await route.fulfill({ status: 200, headers: CORS, contentType: 'application/json', body: '{"ok":true}' });
    });
    await page.goto('/');
    await turboVisit(page, '/about');
    await fillContactForm(page);
    await page.getByRole('button', { name: 'Send' }).click();

    await expect(page.locator('[data-form-status]')).toHaveText('Thanks. Your message was sent.');
    expect(posted.method()).toBe('POST');
    expect(posted.postData()).toContain('visitor@example.com');
    await expect(page.getByLabel('Message', { exact: true })).toHaveValue('');
    expect(new URL(page.url()).pathname).toBe('/about');
    expect(problems).toEqual([]);
  });

  test('reports failure in the page and keeps what the visitor typed', async ({ page }) => {
    await page.route(ENDPOINT, (route) => route.fulfill({ status: 500, headers: CORS, body: 'error' }));
    await page.goto('/about');
    await fillContactForm(page);
    await page.getByRole('button', { name: 'Send' }).click();

    await expect(page.locator('[data-form-status]')).toHaveText(/could not be sent/);
    await expect(page.locator('[data-form-status]')).toHaveAttribute('data-state', 'error');
    await expect(page.getByLabel('Message', { exact: true })).toHaveValue('Do you take orders for Saturday?');
    await expect(page.getByRole('button', { name: 'Send' })).toBeEnabled();
  });

  test('does not post while a required field is empty', async ({ page }) => {
    let requests = 0;
    await page.route(ENDPOINT, (route) => {
      requests += 1;
      return route.fulfill({ status: 200, headers: CORS, body: '{}' });
    });
    await page.goto('/about');
    await page.getByRole('button', { name: 'Send' }).click();
    await expect(page.getByLabel('Name', { exact: true })).toBeFocused();
    expect(requests).toBe(0);
  });

  test('a success message is not kept in a page restored from the Turbo cache', async ({ page }) => {
    await page.route(ENDPOINT, (route) =>
      route.fulfill({ status: 200, headers: CORS, contentType: 'application/json', body: '{"ok":true}' }));
    await page.goto('/about');
    await fillContactForm(page);
    await page.getByRole('button', { name: 'Send' }).click();
    await expect(page.locator('[data-form-status]')).toHaveText(/sent/);
    await turboVisit(page, '/');
    await page.goBack();
    await expect(page.locator('h1')).toHaveText('About');
    await expect(page.locator('[data-form-status]')).toHaveText('');
  });
});
