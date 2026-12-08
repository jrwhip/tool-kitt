// Playwright configuration. The suite starts its own server, so `npx playwright test`
// is the whole command. JavaScript on purpose: nothing in this repo is compiled.
import { defineConfig, devices } from '@playwright/test';
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const PORT = 4173;

// A site with a content/ folder uses the CMS: build it and test what gets deployed.
// A site without one has no build step: test the files as written.
const usesCms = existsSync(fileURLToPath(new URL('./content', import.meta.url)));

// BASE_URL points the suite at a site that is already running, such as an Amplify
// branch URL or the old site during a rebuild. No local server is started then.
const external = process.env.BASE_URL;

export default defineConfig({
  testDir: 'tests',
  fullyParallel: true,
  forbidOnly: Boolean(process.env.CI),
  reporter: 'list',
  use: {
    baseURL: external || `http://localhost:${PORT}`,
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: external
    ? undefined
    : {
        command: usesCms
          ? `node tools/build.mjs && node tools/serve.mjs --root dist --port ${PORT}`
          : `node tools/serve.mjs --port ${PORT}`,
        url: `http://localhost:${PORT}`,
        // Always start fresh, so a CMS site is rebuilt before every run.
        reuseExistingServer: false,
      },
});
