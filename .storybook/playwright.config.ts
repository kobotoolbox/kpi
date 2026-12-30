import { defineConfig } from '@playwright/test'

/** Story tests: renders every story in each browser, failing on errors, failed play functions and a11y violations. */
export default defineConfig({
  testDir: './playwright',
  globalSetup: './playwright/storyIndex.ts',
  // Git ignores it and CI clears it.
  outputDir: '../node_modules/.cache/storybook-playwright/test-results',
  workers: 2,
  reporter: process.env.CI ? 'dot' : 'line',
  // Two WebKits at once starve CI's runner and flake play functions. Listed first, it runs beside the other browsers.
  projects: [
    { name: 'webkit', use: { browserName: 'webkit' }, workers: 1 },
    { name: 'chromium', use: { browserName: 'chromium' } },
    { name: 'firefox', use: { browserName: 'firefox' } },
  ],
})
