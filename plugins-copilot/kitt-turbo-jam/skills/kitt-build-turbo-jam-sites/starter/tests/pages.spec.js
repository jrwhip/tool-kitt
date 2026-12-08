// The standard page checks. Every test is driven by the page list in tests/site.js.
import { test, expect } from '@playwright/test';
import { linkedPages, pages, publishedPages, sameOriginUrls, turboVisit, watchForProblems } from './site.js';

test('the page list matches the published pages', () => {
  expect(pages.map((page) => page.path).sort()).toEqual(publishedPages());
});

for (const { path, title, linksTo } of pages) {
  test.describe(`page ${path}`, () => {
    test('loads directly without errors', async ({ page }) => {
      const problems = watchForProblems(page);
      const response = await page.goto(path);
      expect(response.status()).toBe(200);
      await expect(page).toHaveTitle(title);
      await expect(page.locator('h1')).toHaveCount(1);
      await expect(page.locator('html')).toHaveAttribute('lang', /\S/);
      expect(problems).toEqual([]);
    });

    test('internal links and assets resolve', async ({ page }) => {
      await page.goto(path);
      const urls = await sameOriginUrls(page);
      expect(urls.length).toBeGreaterThan(0);
      const broken = [];
      for (const url of urls) {
        const response = await page.request.get(url);
        if (!response.ok()) broken.push(`${response.status()} ${url}`);
      }
      expect(broken).toEqual([]);
    });

    test('links to exactly the pages listed in linksTo', async ({ page }) => {
      await page.goto(path);
      expect(await linkedPages(page)).toEqual([...linksTo].sort());
    });

    // One test per navigation path: the target must work when Turbo swaps it in,
    // not only when it is loaded directly.
    for (const target of linksTo) {
      test(`navigates to ${target} by Turbo without errors`, async ({ page }) => {
        const problems = watchForProblems(page);
        await page.goto(path);
        await turboVisit(page, target);
        await expect(page).toHaveTitle(pages.find((entry) => entry.path === target).title);
        await expect(page.locator('h1')).toHaveCount(1);
        expect(problems).toEqual([]);
      });
    }

    test('still works after leaving and coming back', async ({ page }) => {
      const other = pages.find((candidate) => candidate.path !== path);
      test.skip(!other, 'needs a second page to navigate to');
      const problems = watchForProblems(page);
      await page.goto(path);
      await turboVisit(page, other.path);
      await page.goBack();
      await expect(page).toHaveTitle(title);
      // Per-page setup must give the same result on a restored page. This site's
      // setup marks the current nav link; assert whatever this site's setup does.
      await expect(page.locator('nav a[aria-current="page"]')).toHaveCount(1);
      expect(problems).toEqual([]);
    });

    test('loads scripts and styles in the head, versioned and tracked', async ({ page }) => {
      await page.goto(path);
      expect(await page.evaluate(() => typeof window.Turbo)).toBe('object');
      // Body scripts run again on every Turbo render; site code belongs in the head.
      await expect(page.locator('body script:not([type="application/ld+json"])')).toHaveCount(0);
      const assets = await page.locator('head link[rel="stylesheet"], head script[src]').evaluateAll((elements) =>
        elements
          .map((element) => ({
            url: element.getAttribute('href') ?? element.getAttribute('src'),
            track: element.getAttribute('data-turbo-track'),
          }))
          .filter((asset) => new URL(asset.url, location.href).origin === location.origin));
      expect(assets.length).toBeGreaterThan(0);
      for (const asset of assets) {
        expect(asset.url, 'local CSS and JS URLs are root-absolute and carry ?v=').toMatch(/^\/[^?]+\?v=[\w.-]+$/);
        expect(asset.track, `${asset.url} needs data-turbo-track="reload"`).toBe('reload');
      }
    });
  });
}

test('a missing page answers 404 with the site 404 page, at any depth', async ({ page }) => {
  const response = await page.goto('/no/such/page');
  expect(response.status()).toBe(404);
  await expect(page.locator('h1')).toHaveCount(1);
  // The 404 page is served at the requested path, so its URLs must be root-absolute.
  for (const url of await sameOriginUrls(page)) {
    expect((await page.request.get(url)).ok(), url).toBe(true);
  }
});
