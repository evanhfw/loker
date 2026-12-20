import { expect, test } from '@playwright/test';
import { CLOSED_TITLE, RAW_JD_SENTINEL, STALE_TITLE } from '../fixtures/jobs';

const BASE_URL = 'http://127.0.0.1:4321';
const MOCK_API = 'http://127.0.0.1:4010';

test.beforeEach(async ({ request }) => {
  await request.delete(`${MOCK_API}/__reports`);
  await request.delete(`${MOCK_API}/__saved`);
});

test('landing, list, and detail render SSR HTML without JS; hidden jobs stay hidden', async ({
  browser,
}) => {
  const context = await browser.newContext({ javaScriptEnabled: false });
  const page = await context.newPage();

  await page.goto(`${BASE_URL}/`);
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Find work that fits');
  await expect(page.locator('meta[name="description"]')).toHaveAttribute('content', /verified/i);
  const homeJsonLd = await page.locator('script[type="application/ld+json"]').first().textContent();
  expect(homeJsonLd).toContain('WebSite');
  await expect(page.getByRole('link', { name: /Browse all jobs/i }).first()).toHaveAttribute(
    'href',
    '/jobs',
  );

  await page.goto(`${BASE_URL}/jobs`);
  await expect(page.getByRole('heading', { level: 1 })).toContainText(
    'Verified jobs in Indonesia',
  );
  await expect(page.locator('article')).toHaveCount(12);
  const listText = await page.locator('body').innerText();
  expect(listText).toContain('Data Analyst');
  expect(listText).not.toContain(CLOSED_TITLE);
  expect(listText).not.toContain(STALE_TITLE);
  expect(listText).not.toContain(RAW_JD_SENTINEL);
  await expect(page.locator('meta[name="robots"]')).toHaveAttribute('content', 'index,follow');
  await expect(page.locator('link[rel="canonical"]')).toHaveAttribute(
    'href',
    `${BASE_URL}/jobs`,
  );

  const pagination = page.getByRole('navigation', { name: 'Pagination' });
  await expect(pagination).toBeVisible();
  await pagination.getByRole('link', { name: 'Page 2' }).click();
  await expect(page).toHaveURL(/\/jobs\?page=2$/);
  await expect(page.locator('article')).toHaveCount(4);
  await expect(page.locator('link[rel="canonical"]')).toHaveAttribute(
    'href',
    `${BASE_URL}/jobs?page=2`,
  );
  await expect(page.locator('link[rel="prev"]')).toHaveAttribute('href', `${BASE_URL}/jobs`);

  await page.goto(`${BASE_URL}/jobs/data-analyst-flip-1`);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Data Analyst');
  await expect(page.locator('body')).toContainText(
    'Data Analyst at Flip. Hybrid full-time role in Jakarta, listed via glints.',
  );
  await expect(page.locator('body')).toContainText('sql');
  await expect(page.locator('body')).not.toContainText(RAW_JD_SENTINEL);
  const applyLink = page.getByRole('link', { name: /Apply for Data Analyst at Flip/i });
  await expect(applyLink).toHaveAttribute('href', 'https://flip.id/careers/data-analyst-1');
  await expect(applyLink).toHaveAttribute('target', '_blank');
  const rel = (await applyLink.getAttribute('rel')) ?? '';
  expect(rel).toContain('noopener');
  expect(rel).toContain('noreferrer');
  expect(rel).toContain('nofollow');
  await expect(page.locator('link[rel="canonical"]')).toHaveAttribute(
    'href',
    `${BASE_URL}/jobs/data-analyst-flip-1`,
  );
  await expect(page.locator('meta[name="robots"]')).toHaveAttribute('content', 'index,follow');

  const jsonLdBlocks = await page.locator('script[type="application/ld+json"]').allTextContents();
  const parsed = jsonLdBlocks.map((block) => JSON.parse(block) as Record<string, unknown>);
  const posting = parsed.find((item) => item['@type'] === 'JobPosting');
  expect(posting).toBeTruthy();
  expect(String(posting?.description)).toContain('Data Analyst at Flip');
  expect(JSON.stringify(posting)).not.toContain(RAW_JD_SENTINEL);

  await page.goto(`${BASE_URL}/jobs/closed-role-900`);
  await expect(page.getByRole('heading', { level: 1 })).toContainText(
    'closed or no longer available',
  );
  await expect(page.locator('body')).not.toContainText(CLOSED_TITLE);
  await expect(page.locator('body')).toContainText('Active similar roles');
  await expect(page.locator('meta[name="robots"]')).toHaveAttribute('content', 'noindex,follow');

  await context.close();
});

test('filters preserve query state, work with keyboard GET, and expose clean pagination', async ({
  browser,
}) => {
  const context = await browser.newContext({ javaScriptEnabled: false });
  const page = await context.newPage();

  await page.goto(`${BASE_URL}/jobs`);
  await page.getByLabel('Search').fill('senior risk');
  await page.getByLabel('Search').press('Enter');
  await expect(page).toHaveURL(/\/jobs\?q=senior\+risk$/);
  await page.getByLabel('Work arrangement / remote').selectOption('remote');
  await page.getByRole('button', { name: 'Apply filters' }).click();

  await expect(page).toHaveURL(/\/jobs\?q=senior\+risk&work=remote$/);
  await expect(page.getByLabel('Search')).toHaveValue('senior risk');
  await expect(page.getByLabel('Work arrangement / remote')).toHaveValue('remote');
  await expect(page.locator('article')).toHaveCount(1);
  await expect(page.locator('article')).toContainText('Senior Risk Analyst');
  await expect(page.locator('article')).toHaveAttribute('data-work-arrangement', 'remote');
  await expect(page.locator('meta[name="robots"]')).toHaveAttribute('content', 'noindex,follow');
  await expect(page.locator('link[rel="canonical"]')).toHaveAttribute(
    'href',
    `${BASE_URL}/jobs?q=senior+risk&work=remote`,
  );

  await page.goto(`${BASE_URL}/jobs?role_family=risk_aml&level=entry`);
  const riskCards = page.locator('article');
  await expect(riskCards.first()).toBeVisible();
  const riskAttrs = await riskCards.evaluateAll((nodes) =>
    nodes.map((node) => ({
      roleFamily: node.getAttribute('data-role-family'),
      level: node.getAttribute('data-level'),
    })),
  );
  expect(riskAttrs.length).toBeGreaterThan(0);
  expect(riskAttrs.every((attrs) => attrs.roleFamily === 'risk_aml' && attrs.level === 'entry')).toBe(
    true,
  );
  await expect(page.locator('body')).toContainText('AML Operations Associate');
  const remoteCards = page.locator('article[data-work-arrangement="remote"]');
  await page.goto(`${BASE_URL}/jobs?work=remote`);
  await expect(remoteCards.first()).toBeVisible();
  const remoteCount = await remoteCards.count();
  expect(remoteCount).toBe(await page.locator('article').count());

  await page.goto(`${BASE_URL}/jobs?employment_type=contract`);
  await expect(page.locator('article')).toHaveCount(1);
  await expect(page.locator('article')).toContainText('Junior Analytics Engineer');

  await page.goto(`${BASE_URL}/jobs?location=Bandung`);
  await expect(page.locator('article')).toHaveCount(1);
  await expect(page.locator('article')).toContainText('Mekari');

  await page.goto(`${BASE_URL}/jobs?page=99`);
  await expect(page).toHaveURL(/\/jobs\?page=2$/);
  await expect(page.locator('article')).toHaveCount(4);

  await page.goto(`${BASE_URL}/jobs?q=no-such-role-xyz`);
  await expect(page.getByRole('heading', { name: 'No verified jobs match these filters' })).toBeVisible();
  await page.getByRole('link', { name: 'Reset all filters' }).click();
  await expect(page).toHaveURL(/\/jobs$/);

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`${BASE_URL}/jobs/data-analyst-flip-1`);
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();

  await context.close();
});

test('report closed calls the API and shows status', async ({ page, request }) => {
  await page.goto(`${BASE_URL}/jobs/data-analyst-flip-1`);
  await page.getByRole('button', { name: 'Report closed' }).click();
  await expect(page.getByRole('status')).toContainText("Thanks — we'll re-check this listing.");

  const response = await request.get(`${MOCK_API}/__reports`);
  const body = (await response.json()) as {
    reports: Array<{ slug: string; body: unknown; cookie: string | null }>;
  };
  expect(body.reports).toHaveLength(1);
  expect(body.reports[0].slug).toBe('data-analyst-flip-1');
  expect(body.reports[0].body).toEqual({ reason: 'closed' });
});

test('report closed form fallback works without JS', async ({ browser, request }) => {
  const context = await browser.newContext({ javaScriptEnabled: false });
  const page = await context.newPage();
  await page.goto(`${BASE_URL}/jobs/data-analyst-flip-1`);
  await page.getByRole('button', { name: 'Report closed' }).click();
  await expect(page).toHaveURL(/reported=1/);
  await expect(page.getByRole('status')).toContainText("Thanks — we'll re-check this listing.");

  const response = await request.get(`${MOCK_API}/__reports`);
  const body = (await response.json()) as { reports: Array<{ slug: string }> };
  expect(body.reports).toHaveLength(1);
  expect(body.reports[0].slug).toBe('data-analyst-flip-1');
  await context.close();
});

test('sitemap, robots, canonical/robots rules, and 404 metadata', async ({ page, request }) => {
  const robotsResponse = await request.get(`${BASE_URL}/robots.txt`);
  expect(robotsResponse.status()).toBe(200);
  expect(robotsResponse.headers()['content-type']).toContain('text/plain');
  const robotsText = await robotsResponse.text();
  expect(robotsText).toContain('Sitemap: http://127.0.0.1:4321/sitemap.xml');
  expect(robotsText).toContain('Disallow: /api/');

  const sitemapResponse = await request.get(`${BASE_URL}/sitemap.xml`);
  expect(sitemapResponse.status()).toBe(200);
  expect(sitemapResponse.headers()['content-type']).toContain('application/xml');
  const sitemap = await sitemapResponse.text();
  expect(sitemap).toContain('<loc>http://127.0.0.1:4321/jobs</loc>');
  expect(sitemap).toContain('<loc>http://127.0.0.1:4321/jobs/data-analyst-flip-1</loc>');
  expect(sitemap).not.toContain('closed-role-900');
  expect(sitemap).not.toContain('stale-role-901');
  expect(sitemap).not.toContain(RAW_JD_SENTINEL);

  await page.goto(`${BASE_URL}/jobs?q=analyst`);
  await expect(page.locator('meta[name="robots"]')).toHaveAttribute('content', 'noindex,follow');

  const notFound = await page.goto(`${BASE_URL}/definitely-not-a-page`);
  expect(notFound?.status()).toBe(404);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Page not found');
  await expect(page.locator('meta[name="robots"]')).toHaveAttribute('content', 'noindex,nofollow');
});


test('save from job detail and job card posts the safe snapshot to the tracker API', async ({
  browser,
  request,
}) => {
  const context = await browser.newContext({ javaScriptEnabled: false });
  const page = await context.newPage();

  await page.goto(`${BASE_URL}/jobs/data-analyst-flip-1`);
  await page.getByRole('button', { name: /Save Data Analyst at Flip to your tracker/i }).click();
  await expect(page).toHaveURL(/saved=1/);
  await expect(page.getByRole('status')).toContainText('Saved to your tracker');

  await page.goto(`${BASE_URL}/jobs`);
  await page.getByRole('button', { name: /Save Data Analyst at Flip to your tracker/i }).click();
  await expect(page).toHaveURL(/saved=1/);
  await expect(page.getByRole('status')).toContainText('Saved to your tracker');

  const response = await request.get(`${MOCK_API}/__saved`);
  const body = (await response.json()) as {
    saved: Array<{ body: { job_key: number; job_snapshot: Record<string, unknown> } }>;
  };
  expect(body.saved).toHaveLength(2);
  expect(body.saved[0]?.body.job_key).toBe(1);
  expect(body.saved[0]?.body.job_snapshot.title).toBe('Data Analyst');
  expect(body.saved[0]?.body.job_snapshot.company).toBe('Flip');
  await context.close();
});
