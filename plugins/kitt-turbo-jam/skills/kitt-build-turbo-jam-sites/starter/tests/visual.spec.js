// Visual comparison tests, tagged @visual. Use them when a site must keep an exact
// appearance (a rebuild of an existing site, a signed-off design).
//
//   Run:               npx playwright test --grep @visual
//   Propose baselines: npx playwright test --grep @visual --update-snapshots
//
// Baselines are PNG files in tests/visual.spec.js-snapshots/, committed to the repo.
// Their names end in the platform (-darwin, -linux), and a baseline made on one
// platform is not used on another. Only a person approves and commits a baseline:
// a screenshot that was generated and accepted in the same run is compared with itself.
import { test, expect } from '@playwright/test';
import { pages, viewports } from './site.js';

test.describe('appearance', { tag: '@visual' }, () => {
  for (const viewport of viewports) {
    for (const { path } of pages) {
      const name = path === '/' ? 'home' : path.replace(/^\/|\/$/g, '').replace(/\//g, '-');

      test(`${path} at ${viewport.name} matches its baseline`, async ({ page }) => {
        await page.setViewportSize(viewport.size);
        await page.goto(path);
        await page.evaluate(() => document.fonts.ready);
        await expect(page).toHaveScreenshot(`${name}-${viewport.name}.png`, { fullPage: true });
      });
    }
  }
});
