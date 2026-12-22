import { defineConfig, devices } from '@playwright/test'

// The user-story tests start at the real admin screen and run against a running
// Keeplane. They are kept out of tests/browser so that nothing there (the
// local-application job, run_regression's browser groups, the existing-gateway
// check) can pick them up. Files run one after another in file-name order, so
// a spec's name starts with its case id (see tests/e2e/user-story-cases.md).
export default defineConfig({
  testDir: '.',
  testMatch: '**/*.spec.ts',
  // The tests that need personal-data detection are run by their own config
  // (playwright.detection.config.ts), in the job that installs it.
  testIgnore: ['detection/**'],
  fullyParallel: false,
  workers: 1,
  retries: 0,
  forbidOnly: !!process.env.CI,
  timeout: 120_000,
  outputDir: '../../test-results/browser-e2e',
  expect: { timeout: 15_000 },
  use: {
    baseURL: process.env.KEEPLANE_BASE_URL ?? 'http://127.0.0.1:3000',
    ...devices['Desktop Chrome'],
    // Off for every test, so nothing typed into a field or sent by a test's API
    // client is kept in a recording. A failure's page snapshot is turned off in
    // the job (PLAYWRIGHT_NO_COPY_PROMPT).
    trace: 'off',
  },
  reporter: [
    ['list'],
    ['json', { outputFile: process.env.PLAYWRIGHT_JSON_OUTPUT_FILE ?? '../../test-results/browser-e2e/results.json' }],
  ],
})
