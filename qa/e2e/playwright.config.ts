import { defineConfig } from '@playwright/test';

const external = process.env.QA_EXTERNAL === '1';
const webURL = (process.env.QA_WEB_URL ?? 'http://127.0.0.1:4321').replace(/\/+$/, '');
const appURL = (process.env.QA_APP_URL ?? 'http://127.0.0.1:3411').replace(/\/+$/, '');
const executablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE;

export default defineConfig({
  testDir: './tests',
  testMatch: '**/*.pw.ts',
  fullyParallel: false,
  workers: 1,
  timeout: 120_000,
  expect: { timeout: 15_000 },
  reporter: [['list']],
  use: {
    baseURL: appURL,
    browserName: 'chromium',
    trace: 'retain-on-failure',
    launchOptions: executablePath ? { executablePath } : {},
  },
  webServer: external
    ? undefined
    : [
        {
          command: 'bun mock-api.ts',
          url: 'http://127.0.0.1:4011/healthz',
          reuseExistingServer: false,
          timeout: 30_000,
        },
        {
          command:
            'bun run build && HOST=127.0.0.1 PORT=4321 PUBLIC_API_ORIGIN=http://127.0.0.1:4011 PUBLIC_WEB_ORIGIN=http://127.0.0.1:4321 PUBLIC_APP_ORIGIN=http://127.0.0.1:3411 OTEL_SDK_DISABLED=true node dist/server/entry.mjs',
          cwd: '../../web',
          url: `${webURL}/healthz`,
          reuseExistingServer: false,
          timeout: 180_000,
        },
        {
          command:
            'bun run build && HOST=127.0.0.1 PORT=3411 ORIGIN=http://127.0.0.1:3411 GO_API_URL=http://127.0.0.1:4011 PUBLIC_WEB_ORIGIN=http://127.0.0.1:4321 PUBLIC_APP_ORIGIN=http://127.0.0.1:3411 OTEL_SDK_DISABLED=true node build/index.js',
          cwd: '../../app',
          url: `${appURL}/healthz`,
          reuseExistingServer: false,
          timeout: 180_000,
        },
      ],
});
