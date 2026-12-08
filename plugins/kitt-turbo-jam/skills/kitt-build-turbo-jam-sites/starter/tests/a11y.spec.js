// Accessibility check: axe finds no WCAG 2.1 A or AA violations on any page.
// axe covers what a machine can detect (contrast, names, roles, landmarks);
// keyboard order and wording still need a person.
import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { pages } from './site.js';

for (const { path } of pages) {
  test(`page ${path} has no detectable accessibility violations`, async ({ page }) => {
    await page.goto(path);
    const results = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
      .analyze();
    expect(results.violations.map((violation) => `${violation.id}: ${violation.help}`)).toEqual([]);
  });
}
