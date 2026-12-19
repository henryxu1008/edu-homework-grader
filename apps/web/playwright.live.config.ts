import { defineConfig } from '@playwright/test'

// The isolated classroom stack is managed by scripts/live_classroom.py.
export default defineConfig({
  testDir: './live',
  outputDir: './test-results/live',
  reporter: [['./live/summary-reporter.ts']],
  preserveOutput: 'never',
  quiet: true,
  retries: 0,
  workers: 1,
  timeout: 180_000,
  expect: { timeout: 20_000 },
  use: {
    baseURL: 'http://localhost:13000',
    browserName: 'chromium',
    trace: 'off',
    screenshot: 'off',
    video: 'off',
    actionTimeout: 20_000,
    navigationTimeout: 30_000,
  },
})
