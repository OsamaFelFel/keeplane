import { defineConfig } from '@playwright/test'
import base from './playwright.config'

// The user-story tests that need an install with personal-data detection (the
// ones under detection/). Everything else is the base config's, including the
// output folder, the JSON report and the rule that nothing typed or sent is
// recorded. Run it with `npx playwright test --config=playwright.detection.config.ts`.
export default defineConfig({
  ...base,
  testMatch: 'detection/**/*.spec.ts',
  testIgnore: [],
})
