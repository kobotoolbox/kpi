import { type Project, defineConfig } from '@playwright/test'

// Two WebKits at once starve the CI runner and make play functions flaky. Listed first, it runs beside the others.
const projects: Array<Project & { name: string }> = [
  { name: 'webkit', use: { browserName: 'webkit' }, workers: 1 },
  { name: 'chromium', use: { browserName: 'chromium' } },
  { name: 'firefox', use: { browserName: 'firefox' } },
]

// Comma-separated project names, e.g. `firefox`. Unset or empty runs every browser.
const browsers = process.env.STORYBOOK_BROWSERS?.split(',').filter(Boolean) ?? []
const projectNames = projects.map((project) => project.name)
const unknownBrowsers = browsers.filter((browser) => !projectNames.includes(browser))
// Fail on typos, which would otherwise skip that browser and still pass.
if (unknownBrowsers.length > 0) {
  throw new Error(`Unknown STORYBOOK_BROWSERS: ${unknownBrowsers.join(', ')}. Use any of: ${projectNames.join(', ')}.`)
}

/** Story tests: renders every story in each browser, failing on errors, failed play functions and a11y violations. */
export default defineConfig({
  testDir: './playwright',
  globalSetup: './playwright/storyIndex.ts',
  // Git ignores it and CI clears it.
  outputDir: '../node_modules/.cache/storybook-playwright/test-results',
  workers: 2,
  reporter: process.env.CI ? 'dot' : 'line',
  projects: projects.filter((project) => browsers.length === 0 || browsers.includes(project.name)),
})
