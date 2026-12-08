// The page inventory and the helpers every spec shares.
//
// `pages` is the list the suite is driven by, and the tester keeps it true:
// tests/pages.spec.js fails when a published page is missing from it, when a
// listed page has no file, or when a page's links differ from `linksTo`.
//
//   path     the clean URL visitors use
//   title    text or pattern the <title> must match. Match the part the developer
//            owns, not text the site owner can edit in the CMS.
//   linksTo  every other listed page this page links to. Each entry is one
//            navigation path and gets its own Turbo navigation test.

import { existsSync, readdirSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const pages = [
  { path: '/', title: /\S/, linksTo: ['/about'] },
  { path: '/about', title: /^About \| /, linksTo: ['/'] },
];

// Viewports for the @visual tests. Fixed sizes, so baselines are comparable.
export const viewports = [
  { name: 'mobile', size: { width: 390, height: 844 } },
  { name: 'desktop', size: { width: 1280, height: 800 } },
];

const SITE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const usesCms = existsSync(path.join(SITE, 'content'));

// The directory the test server serves: dist/ for a CMS site, the repo root otherwise.
export const servedRoot = usesCms ? path.join(SITE, 'dist') : SITE;

// Directories that never hold pages.
const NOT_PAGES = ['node_modules', 'dist', 'tests', 'tools', 'content', 'admin', 'vendor', 'kit',
  'test-results', 'playwright-report', 'specs', 'requirements', 'crew-contracts'];

// Clean URL of every .html page under the served root, except the 404 page.
export function publishedPages(directory = servedRoot, prefix = '/') {
  const found = [];
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    if (entry.name.startsWith('.')) continue;
    if (entry.isDirectory()) {
      if (NOT_PAGES.includes(entry.name)) continue;
      found.push(...publishedPages(path.join(directory, entry.name), `${prefix}${entry.name}/`));
    } else if (entry.name === 'index.html') {
      found.push(prefix);
    } else if (entry.name.endsWith('.html') && !(prefix === '/' && entry.name === '404.html')) {
      found.push(prefix + entry.name.slice(0, -'.html'.length));
    }
  }
  return found.sort();
}

// Record everything that should never happen on a healthy page: console errors,
// uncaught exceptions, and responses with an error status.
export function watchForProblems(page) {
  const problems = [];
  page.on('console', (message) => {
    if (message.type() === 'error') problems.push(`console error: ${message.text()}`);
  });
  page.on('pageerror', (error) => problems.push(`uncaught exception: ${error.message}`));
  page.on('response', (response) => {
    if (response.status() >= 400) problems.push(`${response.status()} ${response.url()}`);
  });
  return problems;
}

// Every same-origin URL the current page links to or loads. Fragments are dropped
// and links within the page itself (href="#main") are skipped.
export async function sameOriginUrls(page) {
  const urls = await page.evaluate(() => {
    const found = new Set();
    const add = (value) => {
      if (!value || value.startsWith('#')) return;
      const url = new URL(value, document.baseURI);
      if (url.origin !== location.origin) return;
      url.hash = '';
      found.add(url.href);
    };
    for (const element of document.querySelectorAll('a[href], link[href]')) add(element.getAttribute('href'));
    for (const element of document.querySelectorAll('[src]')) add(element.getAttribute('src'));
    for (const element of document.querySelectorAll('[srcset]')) {
      for (const candidate of element.getAttribute('srcset').split(',')) add(candidate.trim().split(/\s+/)[0]);
    }
    return [...found];
  });
  return urls.sort();
}

// The listed pages the current page links to, as clean URLs, without itself.
export async function linkedPages(page) {
  const listed = pages.map((entry) => entry.path);
  const clean = (pathname) => pathname.replace(/\.html$/, '').replace(/\/index$/, '/');
  const targets = await page.evaluate(() =>
    [...document.querySelectorAll('a[href]')]
      .map((link) => new URL(link.href))
      .filter((url) => url.origin === location.origin)
      .map((url) => url.pathname));
  const here = clean(new URL(page.url()).pathname);
  return [...new Set(targets.map(clean))].filter((target) => listed.includes(target) && target !== here).sort();
}

// Follow a link to `target` on the current page, the way a visitor does. When the
// page has no such link, ask Turbo to visit it. Fails when the navigation was a
// full page load instead of a Turbo visit.
export async function turboVisit(page, target) {
  await page.evaluate(() => {
    window.__sameDocument = true;
    window.__turboLoads = 0;
    document.addEventListener('turbo:load', () => { window.__turboLoads += 1; });
  });
  const link = page.locator(`a[href="${target}"]`).first();
  if (await link.count()) await link.click();
  else await page.evaluate((url) => window.Turbo.visit(url), target);
  await page.waitForURL((url) => url.pathname === target);
  const arrivedByTurbo = await page
    .waitForFunction(() => window.__sameDocument === true && window.__turboLoads > 0, null, { timeout: 5000 })
    .then(() => true, () => false);
  if (!arrivedByTurbo) throw new Error(`${target} was reached by a full page load, not a Turbo visit`);
}
