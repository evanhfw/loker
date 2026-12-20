import { defineConfig } from '@playwright/test';

const baseURL = 'http://127.0.0.1:4321';
const executablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE;

export default defineConfig({
  testDir: './tests/e2e',
  testMatch: '**/*.pw.ts',
  fullyParallel: false,
  workers: 1,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: [['list']],
  use: {
    baseURL,
    browserName: 'chromium',
    trace: 'retain-on-failure',
    launchOptions: executablePath ? { executablePath } : {},
  },
  webServer: [
    {
      command: 'bun tests/e2e/mock-api.ts',
      url: 'http://127.0.0.1:4010/healthz',
      reuseExistingServer: false,
      timeout: 30_000,
    },
    {
      command:
        'bun run build && HOST=127.0.0.1 PORT=4321 PUBLIC_API_ORIGIN=http://127.0.0.1:4010 PUBLIC_WEB_ORIGIN=http://127.0.0.1:4321 node dist/server/entry.mjs',
      url: `${baseURL}/healthz`,
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
});
