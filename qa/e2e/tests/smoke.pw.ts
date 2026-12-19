import { expect, test, type BrowserContext, type Page, type APIRequestContext } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { readFileSync } from 'node:fs';

const EXTERNAL = process.env.QA_EXTERNAL === '1';
const WEB_URL = (process.env.QA_WEB_URL ?? 'http://127.0.0.1:4321').replace(/\/+$/, '');
const APP_URL = (process.env.QA_APP_URL ?? 'http://127.0.0.1:3411').replace(/\/+$/, '');
const MOCK_API = 'http://127.0.0.1:4011';
const SESSION_COOKIE = process.env.QA_SESSION_COOKIE ?? '';
const ALLOW_STAGING_WRITE = ['1', 'true', 'yes'].includes(
  (process.env.QA_ALLOW_STAGING_WRITE ?? '').toLowerCase(),
);

const SYNTHETIC_PDF = Buffer.from(
  [
    '%PDF-1.4',
    '1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj',
    '2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj',
    '3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >> endobj',
    '4 0 obj << /Length 0 >> stream',
    'endstream endobj',
    '%%EOF',
  ].join('\n'),
);

test.describe.configure({ mode: 'serial' });

async function expectNoSeriousA11y(page: Page, label: string) {
  // Evaluate the settled state so in-flight entrance opacity does not create
  // false color-contrast failures; reduced-motion users see the same final UI.
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.waitForTimeout(50);
  const results = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze();
  const serious = results.violations.filter(
    (violation) => violation.impact === 'critical' || violation.impact === 'serious',
  );
  expect(
    serious.map((violation) => ({
      id: violation.id,
      impact: violation.impact,
      nodes: violation.nodes.map((node) => node.target),
    })),
    `${label} has serious/critical accessibility violations`,
  ).toEqual([]);
}

async function resetMock(request: APIRequestContext) {
  if (EXTERNAL) return;
  const response = await request.post(`${MOCK_API}/__reset`);
  expect(response.ok()).toBe(true);
}

async function setMockMode(request: APIRequestContext, modes: Record<string, boolean>) {
  if (EXTERNAL) return;
  const response = await request.post(`${MOCK_API}/__mode`, { data: modes });
  expect(response.ok()).toBe(true);
}

async function mockState(request: APIRequestContext): Promise<Record<string, any>> {
  const response = await request.get(`${MOCK_API}/__state`);
  expect(response.ok()).toBe(true);
  return (await response.json()) as Record<string, any>;
}

async function injectSessionCookie(context: BrowserContext) {
  if (!EXTERNAL) {
    await context.addCookies([
      { name: 'loker_session', value: 'test-session', url: APP_URL },
      { name: 'loker_csrf', value: 'csrf-test.sig', url: APP_URL },
    ]);
    return;
  }
  if (!SESSION_COOKIE) return;
  const [name, ...rest] = SESSION_COOKIE.includes('=')
    ? SESSION_COOKIE.split('=')
    : ['loker_session', SESSION_COOKIE];
  await context.addCookies([{ name, value: rest.join('='), url: APP_URL }]);
}

test.beforeEach(async ({ request }) => {
  await resetMock(request);
});

test('public smoke: landing -> jobs -> job detail with accessibility checks', async ({
  page,
}) => {
  await page.goto(`${WEB_URL}/`);
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Find work that fits');
  await expectNoSeriousA11y(page, 'landing');

  await page.getByRole('navigation', { name: 'Primary' }).getByRole('link', { name: 'Jobs' }).click();
  await expect(page).toHaveURL(new RegExp(`${WEB_URL.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}/jobs$`));
  await expect(page.getByRole('heading', { level: 1 })).toContainText(
    'Verified jobs in Indonesia',
  );
  await expect(page.locator('article').first()).toBeVisible();
  await expectNoSeriousA11y(page, 'jobs list');

  await page.getByRole('link', { name: /View details for Data Analyst/i }).first().click();
  await expect(page).toHaveURL(/\/jobs\/data-analyst-flip-1$/);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Data Analyst');
  await expectNoSeriousA11y(page, 'job detail');
});

test('authenticated smoke: sign-in mock -> upload CV -> approve facts -> tailor -> export -> dismiss pick', async ({
  page,
  context,
  request,
}) => {
  test.skip(EXTERNAL && !SESSION_COOKIE, 'QA_SESSION_COOKIE is required for staging e2e');
  test.skip(EXTERNAL && !ALLOW_STAGING_WRITE, 'Staging writes require QA_ALLOW_STAGING_WRITE=1');

  if (EXTERNAL) {
    await page.goto(`${WEB_URL}/`);
    await expect(page.getByRole('heading', { level: 1 })).toContainText('Find work that fits');
    await page.goto(`${WEB_URL}/jobs`);
    await expect(page.getByRole('heading', { level: 1 })).toContainText(
      'Verified jobs in Indonesia',
    );
    await injectSessionCookie(context);
    await page.goto(`${APP_URL}/onboarding`);
  } else {
    await page.goto(`${WEB_URL}/`);
    await page
      .getByRole('navigation', { name: 'Primary' })
      .getByRole('link', { name: 'Workspace' })
      .click();
    await expect(page).toHaveURL(new RegExp(`^${APP_URL.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}/?$`));
    await page.getByRole('link', { name: 'Sign in' }).click();
    await expect(page).toHaveURL(/\/login$/);
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Sign in');
    await expectNoSeriousA11y(page, 'login');

    await page.getByLabel('Email address').fill('test.user@example.invalid');
    await page.getByRole('button', { name: 'Email me a magic link' }).click();
    await expect(page.getByRole('status')).toContainText('Check your email');
    const state = await mockState(request);
    expect(state.magic_link_emails).toContain('test.user@example.invalid');

    await page.goto(`${APP_URL}/login/verify?token=test-magic-token`);
    await page.waitForURL(/\/onboarding$/);
  }

  await expect(page.getByRole('heading', { level: 1 })).toContainText(
    'Set up your profile from your CV',
  );
  await expectNoSeriousA11y(page, 'onboarding');

  await page.locator('#cv-file-input').setInputFiles({
    name: 'synthetic-test-user-cv.pdf',
    mimeType: 'application/pdf',
    buffer: SYNTHETIC_PDF,
  });
  const uploadResponsePromise = page.waitForResponse(
    (response) =>
      response.url().includes('/api/app/cvs/upload') && response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: /Upload and parse CV/ }).click();
  const uploadResponse = await uploadResponsePromise;
  expect(uploadResponse.status()).toBe(201);
  await expect(page.getByText('synthetic-test-user-cv.pdf').first()).toBeVisible();

  const reviewButton = page.getByRole('button', { name: 'Review proposed facts' });
  await expect(reviewButton).toBeEnabled({ timeout: EXTERNAL ? 90_000 : 25_000 });
  await reviewButton.click();
  await expect(page.getByRole('heading', { name: 'Review proposed facts' })).toBeVisible();

  const firstProposal = page.locator('article[aria-label*="Proposed"]').first();
  await expect(firstProposal).toBeVisible({ timeout: EXTERNAL ? 90_000 : 15_000 });
  await firstProposal.getByRole('button', { name: 'Approve fact' }).click();
  await expect(page.getByText('Fact approved and saved to your profile.')).toBeVisible();
  await expect(page.getByText('1 fact approved.')).toBeVisible();
  await expectNoSeriousA11y(page, 'fact review');

  await page.getByRole('button', { name: 'Continue to preferences' }).click();
  await expect(
    page.getByRole('heading', { name: 'Preferences & finish' }),
  ).toBeVisible();
  await page.getByRole('button', { name: 'Save preferences' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Preferences saved.' })).toBeVisible();
  await page.getByRole('button', { name: 'Finish onboarding' }).click();
  await page.waitForURL(/\/profile\?welcome=1$/);
  await expect(page.getByText('Onboarding complete.', { exact: false })).toBeVisible();
  await expect(page.getByText(/Signed in as/)).toContainText('test.user@example.invalid');
  await expectNoSeriousA11y(page, 'profile');

  // Tailored artifact (mock seed application links a tailored resume artifact).
  await page.goto(`${APP_URL}/tracker`);
  await expect(page.getByRole('heading', { level: 1 })).toContainText(
    'Saved jobs and applications',
  );
  await expectNoSeriousA11y(page, 'tracker');
  await page.getByRole('link', { name: 'Tailored resume' }).first().click();
  await expect(page).toHaveURL(/\/artifacts\/resume\//);
  await expect(page.getByText('Tailored resume').first()).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Resume content' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Fact check' })).toBeVisible();
  await expectNoSeriousA11y(page, 'tailored artifact');

  // Data export download.
  await page.goto(`${APP_URL}/profile`);
  const downloadPromise = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Download my data' }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe('loker-export.json');
  const exportPath = await download.path();
  expect(exportPath).toBeTruthy();
  const exported = JSON.parse(readFileSync(exportPath as string, 'utf8')) as {
    user?: { email?: string };
    facts?: Array<Record<string, unknown>>;
    cv_documents?: Array<Record<string, unknown>>;
    tailored_resumes?: unknown[];
  };
  expect(exported.user?.email).toBe('test.user@example.invalid');
  expect(exported.facts?.length ?? 0).toBeGreaterThanOrEqual(1);
  expect(exported.cv_documents?.[0]?.['r2_object_key'] ?? null).toBeNull();
  expect(exported.tailored_resumes?.length).toBeGreaterThanOrEqual(1);

  // Daily Picks dismiss.
  await page.goto(`${APP_URL}/picks`);
  await expect(page.getByRole('heading', { name: 'Daily Picks' })).toBeVisible();
  await expectNoSeriousA11y(page, 'daily picks');
  const cards = page.locator('article[aria-label$="application"], main article').filter({
    has: page.getByRole('button', { name: 'Not for me' }),
  });
  const beforeCount = await cards.count();
  expect(beforeCount).toBeGreaterThan(0);
  const firstCard = cards.first();
  await firstCard.getByRole('button', { name: 'Not for me' }).click();
  await firstCard.getByRole('button', { name: 'Not relevant' }).click();
  await expect(
    page.getByRole('status').filter({
      hasText: 'Hidden. This job will not appear in future Daily Picks.',
    }),
  ).toBeVisible();
  await expect(cards).toHaveCount(beforeCount - 1);

  if (!EXTERNAL) {
    const state = await mockState(request);
    expect(state.cv_uploads).toBe(1);
    expect(state.fact_count).toBe(1);
    expect(state.export_requests).toBe(1);
    expect(
      state.pick_statuses.some(
        (pick: { status: string; dismissed_reason: string }) =>
          pick.status === 'dismissed' && pick.dismissed_reason === 'not_relevant',
      ),
    ).toBe(true);
  }
});

test('error and empty states render safe recovery UI', async ({ page, context, request }) => {
  test.skip(EXTERNAL, 'error/empty states use the deterministic local mock');

  await setMockMode(request, { failJobs: true });
  const failedJobs = await page.goto(`${WEB_URL}/jobs`);
  expect(failedJobs?.status()).toBe(503);
  await expect(
    page.getByRole('heading', { name: 'Jobs are temporarily unavailable' }),
  ).toBeVisible();
  await expectNoSeriousA11y(page, 'jobs error state');

  const failedDetail = await page.goto(`${WEB_URL}/jobs/data-analyst-flip-1`);
  expect(failedDetail?.status()).toBe(503);
  await expect(
    page.getByRole('heading', { name: 'This job is temporarily unavailable' }),
  ).toBeVisible();

  await setMockMode(request, { failJobs: false, emptyJobs: true });
  await page.goto(`${WEB_URL}/jobs`);
  await expect(
    page.getByRole('heading', { name: 'No verified jobs available right now' }),
  ).toBeVisible();

  await setMockMode(request, { emptyJobs: false });
  const missing = await page.goto(`${WEB_URL}/definitely-not-a-page`);
  expect(missing?.status()).toBe(404);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Page not found');

  await injectSessionCookie(context);

  await setMockMode(request, { emptyPicks: true });
  await page.goto(`${APP_URL}/picks`);
  await expect(page.getByRole('heading', { name: 'No picks for today yet' })).toBeVisible();
  await expectNoSeriousA11y(page, 'picks empty state');

  await setMockMode(request, { emptyPicks: false, failPicks: true });
  await page.goto(`${APP_URL}/picks`);
  await expect(page.getByRole('alert').filter({ hasText: /unavailable/i })).toBeVisible();
  await expectNoSeriousA11y(page, 'picks error state');

  await setMockMode(request, { failPicks: false, emptyApplications: true, emptySaved: true });
  await page.goto(`${APP_URL}/tracker`);
  await expect(page.getByText('No applications tracked yet.')).toBeVisible();
  await expectNoSeriousA11y(page, 'tracker empty state');

  await setMockMode(request, { failMe: true });
  await page.goto(`${APP_URL}/onboarding`);
  await expect(page.getByRole('alert').filter({ hasText: /could not load/i })).toBeVisible();
  await expectNoSeriousA11y(page, 'onboarding error state');

  await setMockMode(request, { failMe: false });
  await page.goto(`${APP_URL}/artifacts/resume/not-a-uuid`);
  await expect(page.getByRole('alert').filter({ hasText: 'This artifact link is invalid.' })).toBeVisible();
});
