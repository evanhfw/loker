import { expect, test } from '@playwright/test';

declare global {
  interface Window {
    __landingPerf?: { lcp: number; cls: number };
  }
}

const BASE_URL = 'http://127.0.0.1:4321';

test('landing content is visible without JS and all sections render statically', async ({ browser }) => {
  const context = await browser.newContext({ javaScriptEnabled: false });
  const page = await context.newPage();
  await page.goto(`${BASE_URL}/`);

  await expect(page.getByRole('heading', { level: 1 })).toContainText('Find work that fits');
  for (const heading of [
    'From verified listing to a tailored application',
    'Latest verified jobs',
    'One profile. A tailored application for every role.',
    'Start with a verified job. Apply with a stronger story.',
  ]) {
    await expect(page.getByRole('heading', { name: heading })).toBeVisible();
  }

  await expect(page.locator('#how-it-works [data-reveal-group] > li')).toHaveCount(4);
  await expect(page.locator('#featured-jobs article').first()).toBeVisible();
  await expect(page.locator('#resume-value')).toBeVisible();

  const search = page.getByLabel('Search verified jobs');
  await search.fill('analyst');
  await search.press('Enter');
  await expect(page).toHaveURL(/\/jobs\?q=analyst$/);
  await context.close();
});

test('landing loads GSAP only here, reveals content on scroll, and job pages ship no animation library', async ({
  page,
  request,
}) => {
  const jsUrls: string[] = [];
  page.on('response', (response) => {
    if (response.request().resourceType() === 'script') jsUrls.push(response.url());
  });

  await page.goto(`${BASE_URL}/`);
  await page.waitForFunction(() => {
    const el = document.querySelector('[data-reveal]');
    return el instanceof HTMLElement && el.style.opacity !== '';
  });

  const homeResources = await page.evaluate(() =>
    performance
      .getEntriesByType('resource')
      .map((entry) => entry.name)
      .filter((name) => name.endsWith('.js')),
  );
  expect(homeResources.some((url) => /\/_astro\/LandingMotion\..*\.js$/.test(url))).toBe(true);

  const homeScriptBodies = await Promise.all(
    jsUrls.map(async (url) => (await request.get(url)).text()),
  );
  expect(homeScriptBodies.some((body) => body.includes('ScrollTrigger'))).toBe(true);

  await page.locator('#resume-value').scrollIntoViewIfNeeded();
  await expect(page.locator('#resume-value')).toBeVisible();
  await page.locator('#landing-cta-heading').scrollIntoViewIfNeeded();
  await expect(page.locator('#landing-cta-heading')).toBeVisible();

  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(
    true,
  );

  for (const path of ['/jobs', '/jobs/data-analyst-flip-1']) {
    const jobPage = await page.context().newPage();
    const jobJs: string[] = [];
    jobPage.on('response', (response) => {
      if (response.request().resourceType() === 'script') jobJs.push(response.url());
    });
    await jobPage.goto(`${BASE_URL}${path}`);
    await jobPage.waitForLoadState('networkidle');
    const html = await jobPage.content();
    expect(html).not.toContain('LandingMotion');
    expect(html).not.toContain('ScrollTrigger');
    for (const url of jobJs) {
      const body = await (await request.get(url)).text();
      expect(body).not.toContain('ScrollTrigger');
      expect(body).not.toContain('_gsap');
    }
    await jobPage.close();
  }
});

test('reduced-motion disables landing animations and reveals all content statically', async ({
  browser,
  request,
}) => {
  const context = await browser.newContext({ reducedMotion: 'reduce' });
  const page = await context.newPage();
  const scriptUrls: string[] = [];
  page.on('response', (response) => {
    if (response.request().resourceType() === 'script') scriptUrls.push(response.url());
  });
  await page.goto(`${BASE_URL}/`);
  await page.waitForLoadState('networkidle');
  await page.waitForTimeout(800);

  expect(await page.evaluate(() => matchMedia('(prefers-reduced-motion: reduce)').matches)).toBe(
    true,
  );
  for (const url of scriptUrls) {
    const body = await (await request.get(url)).text();
    expect(body).not.toContain('ScrollTrigger');
    expect(body).not.toContain('_gsap');
  }
  const styles = await page.evaluate(() => {
    const hero = document.querySelector('.landing-rise');
    const reveal = document.querySelector('[data-reveal]');
    const float = document.querySelector('[data-hero-float]');
    return {
      heroAnimation: hero ? getComputedStyle(hero).animationName : null,
      heroOpacity: hero ? getComputedStyle(hero).opacity : null,
      revealOpacity: reveal ? getComputedStyle(reveal).opacity : null,
      revealInline: reveal ? reveal.getAttribute('style') : null,
      floatStyle: float ? float.getAttribute('style') : null,
      cardTransition: getComputedStyle(document.querySelector('.loker-card-interactive')!).transitionDuration,
    };
  });
  expect(styles.heroAnimation).toBe('none');
  expect(styles.heroOpacity).toBe('1');
  expect(styles.revealOpacity).toBe('1');
  expect(styles.revealInline ?? '').not.toContain('opacity');
  expect(styles.floatStyle ?? '').not.toContain('transform');
  expect(styles.cardTransition.split(',').every((value) => parseFloat(value) < 0.001)).toBe(true);
  await context.close();
});

test('landing uses only local assets and exposes keyboard focus states', async ({ page }) => {
  const external: string[] = [];
  page.on('request', (req) => {
    const url = req.url();
    if (!url.startsWith(BASE_URL) && !url.startsWith('data:')) external.push(url);
  });

  await page.goto(`${BASE_URL}/`);
  await page.waitForLoadState('networkidle');
  expect(external).toEqual([]);

  await page.keyboard.press('Tab');
  const skipLink = page.getByRole('link', { name: 'Skip to main content' });
  await expect(skipLink).toBeFocused();
  const outline = await skipLink.evaluate((el) => getComputedStyle(el).outlineStyle);
  expect(outline).not.toBe('none');
});

test('landing meets mobile LCP and CLS budgets under throttled 4G + 4x CPU', async ({ browser }) => {
  const context = await browser.newContext({
    viewport: { width: 390, height: 844 },
    deviceScaleFactor: 2,
    isMobile: true,
    hasTouch: true,
  });
  const page = await context.newPage();
  const client = await context.newCDPSession(page);
  await client.send('Network.enable');
  await client.send('Network.emulateNetworkConditions', {
    offline: false,
    latency: 150,
    downloadThroughput: (1.6 * 1024 * 1024) / 8,
    uploadThroughput: (750 * 1024) / 8,
  });
  await client.send('Emulation.setCPUThrottlingRate', { rate: 4 });

  await page.addInitScript(() => {
    const perf = { lcp: 0, cls: 0 };
    window.__landingPerf = perf;
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) perf.lcp = entry.startTime;
    }).observe({ type: 'largest-contentful-paint', buffered: true });
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        if ('value' in entry && typeof entry.value === 'number') {
          if (!('hadRecentInput' in entry && entry.hadRecentInput === true)) {
            perf.cls += entry.value;
          }
        }
      }
    }).observe({ type: 'layout-shift', buffered: true });
  });

  await page.goto(`${BASE_URL}/`, { waitUntil: 'load' });
  await page.waitForFunction(() => {
    const lcp = window.__landingPerf?.lcp;
    return typeof lcp === 'number' && lcp > 0;
  });
  await page.waitForTimeout(800);
  const perf = await page.evaluate(() => window.__landingPerf ?? { lcp: 0, cls: 0 });

  console.log(`throttled mobile landing LCP=${perf.lcp.toFixed(0)}ms CLS=${perf.cls.toFixed(4)}`);
  expect(perf.lcp).toBeGreaterThan(0);
  expect(perf.lcp).toBeLessThan(2500);
  expect(perf.cls).toBeLessThan(0.1);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(
    true,
  );
  await context.close();
});
