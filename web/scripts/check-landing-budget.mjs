#!/usr/bin/env bun
/**
 * Landing performance budget check (CI + local, runs after `bun run build`).
 *
 * 1. Static guard: GSAP/ScrollTrigger may only be imported by the landing
 *    island, and the island may only be mounted by the landing page.
 * 2. Boot the built Astro server against a local mock API, collect the real
 *    JS module graph loaded by `/`, `/jobs`, and a job detail page, and assert
 *    gzip budgets plus zero animation library on job pages.
 */
import { spawn } from 'node:child_process';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';

const WEB_ROOT = resolve(import.meta.dir, '..');
const DIST = join(WEB_ROOT, 'dist');
const SRC = join(WEB_ROOT, 'src');

const BUDGETS = {
  landingAnimationGzipBytes: 50 * 1024,
  landingTotalJsGzipBytes: 75 * 1024,
  jobPagesAnimationBytes: 0,
};

const failures = [];
const notes = [];

function fail(message) {
  failures.push(message);
}

function gzipBytes(text) {
  return Bun.gzipSync(new TextEncoder().encode(text), { level: 9 }).byteLength;
}

function listFiles(dir) {
  const entries = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) entries.push(...listFiles(path));
    else entries.push(path);
  }
  return entries;
}

function checkSourceGuards() {
  const files = listFiles(SRC).filter((file) => /\.(astro|svelte|ts|js|mjs)$/.test(file));
  const importersOfGsap = [];
  const importersOfLandingMotion = [];
  const importersOfMotionModule = [];

  for (const file of files) {
    const content = readFileSync(file, 'utf8');
    const rel = relative(WEB_ROOT, file);
    if (/(?:from\s+|import\s*\(\s*)['"]gsap(?:\/[^'"]*)?['"]/.test(content)) {
      importersOfGsap.push(rel);
    }
    if (/components\/LandingMotion\.svelte|['"]\.\/LandingMotion\.svelte['"]/.test(content)) {
      importersOfLandingMotion.push(rel);
    }
    if (/['"](?:\.\.\/|\.\/)lib\/landing-motion['"]/.test(content)) {
      importersOfMotionModule.push(rel);
    }
    if (
      /(?:src\/layouts\/Layout\.astro|src\/pages\/jobs\/)/.test(file) &&
      /ScrollTrigger|gsap|LandingMotion/.test(content)
    ) {
      fail(`${rel} must not reference GSAP, ScrollTrigger, or the landing island.`);
    }
  }

  if (importersOfGsap.length !== 1 || importersOfGsap[0] !== 'src/lib/landing-motion.ts') {
    fail(
      `GSAP must only be imported by src/lib/landing-motion.ts; found: ${
        importersOfGsap.join(', ') || 'none'
      }`,
    );
  }

  if (
    importersOfMotionModule.length !== 1 ||
    importersOfMotionModule[0] !== 'src/components/LandingMotion.svelte'
  ) {
    fail(
      `Landing motion module must only be imported by LandingMotion.svelte; found: ${
        importersOfMotionModule.join(', ') || 'none'
      }`,
    );
  }

  if (importersOfLandingMotion.length !== 1 || importersOfLandingMotion[0] !== 'src/pages/index.astro') {
    fail(
      `LandingMotion must only be imported by src/pages/index.astro; found: ${
        importersOfLandingMotion.join(', ') || 'none'
      }`,
    );
  }

  const indexSource = readFileSync(join(SRC, 'pages', 'index.astro'), 'utf8');
  if (!/<LandingMotion[^>]*client:visible/.test(indexSource)) {
    fail('src/pages/index.astro must mount <LandingMotion client:visible />.');
  }

  const layoutSource = readFileSync(join(SRC, 'layouts', 'Layout.astro'), 'utf8');
  if (/gsap|ScrollTrigger|LandingMotion/.test(layoutSource)) {
    fail('Shared Layout.astro must not reference GSAP, ScrollTrigger, or LandingMotion.');
  }
}

function extractAssetUrls(html) {
  const urls = new Set();
  const pattern = /(?:component-url|renderer-url|src|href)="(\/_astro\/[^"]+\.js)"/g;
  for (const match of html.matchAll(pattern)) urls.add(match[1]);
  return urls;
}

async function collectJsGraph(baseUrl, initialUrls) {
  const modules = new Map();
  const queue = [...initialUrls];
  while (queue.length > 0) {
    const url = queue.shift();
    if (!url || modules.has(url)) continue;
    const response = await fetch(`${baseUrl}${url}`);
    if (!response.ok) throw new Error(`Failed to fetch ${url}: ${response.status}`);
    const text = await response.text();
    modules.set(url, text);
    for (const match of text.matchAll(
      /(?:from|import)\s*(?:\(\s*)?["'`](\.\/[^"'`]+\.js)["'`]/g,
    )) {
      queue.push(new URL(match[1], `${baseUrl}${url}`).pathname);
    }
  }
  return modules;
}

function isAnimationModule(text) {
  return text.includes('ScrollTrigger') || text.includes('_gsap');
}

function summarizeJs(modules) {
  let totalGzip = 0;
  let animationGzip = 0;
  const animationUrls = [];
  for (const [url, text] of modules) {
    const size = gzipBytes(text);
    totalGzip += size;
    if (isAnimationModule(text)) {
      animationGzip += size;
      animationUrls.push(url);
    }
  }
  return { totalGzip, animationGzip, animationUrls };
}

const MOCK_JOB = {
  job_key: 1,
  slug: 'smoke-job-1',
  cluster_key: 'smoke-cluster-1',
  title: 'Data Analyst',
  company: 'Flip',
  company_domain: 'flip.id',
  company_logo_url: null,
  company_verified: true,
  location: 'Jakarta',
  work_arrangement: 'hybrid',
  employment_type: 'full_time',
  salary_min: 10000000,
  salary_max: 15000000,
  salary_currency: 'IDR',
  salary_display: 'IDR 10,000,000 - 15,000,000',
  role_family: 'data_ai',
  level: 'entry',
  summary: 'Data Analyst at Flip. Hybrid full-time role in Jakarta, listed via glints.',
  skill_tags: ['sql', 'python'],
  apply_url: 'https://flip.id/careers/data-analyst-1',
  source: 'glints',
  verified: true,
  last_verified_at: '2026-12-19T02:15:00Z',
  posted_at: '2026-12-18T09:00:00Z',
};

async function freePort() {
  const probe = Bun.serve({ hostname: '127.0.0.1', port: 0, fetch: () => new Response('') });
  const port = probe.port;
  probe.stop(true);
  return port;
}

async function waitForServer(url, child) {
  const deadline = Date.now() + 20_000;
  let exited = false;
  child.once('exit', () => {
    exited = true;
  });
  while (Date.now() < deadline) {
    if (exited) throw new Error('Built web server exited before becoming ready.');
    try {
      const response = await fetch(url);
      if (response.ok) return;
    } catch {
      // still starting
    }
    await Bun.sleep(100);
  }
  throw new Error(`Timed out waiting for ${url}`);
}

async function checkBuiltOutput() {
  if (!existsSync(join(DIST, 'server', 'entry.mjs'))) {
    fail('dist/server/entry.mjs is missing; run `bun run build` first.');
    return;
  }

  const mock = Bun.serve({
    hostname: '127.0.0.1',
    port: 0,
    fetch(request) {
      const path = new URL(request.url).pathname;
      if (path === '/v1/jobs') return Response.json({ jobs: [MOCK_JOB], count: 1 });
      if (path === '/v1/jobs/smoke-job-1') return Response.json(MOCK_JOB);
      return Response.json({ error: 'not found' }, { status: 404 });
    },
  });

  const port = await freePort();
  const baseUrl = `http://127.0.0.1:${port}`;
  const child = spawn('node', ['dist/server/entry.mjs'], {
    cwd: WEB_ROOT,
    env: {
      ...process.env,
      HOST: '127.0.0.1',
      PORT: String(port),
      PUBLIC_API_ORIGIN: `http://127.0.0.1:${mock.port}`,
      PUBLIC_WEB_ORIGIN: baseUrl,
      OTEL_SDK_DISABLED: 'true',
    },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let stderr = '';
  child.stderr.on('data', (chunk) => {
    stderr += chunk.toString();
  });

  try {
    await waitForServer(`${baseUrl}/healthz`, child);

    const [homeHtml, jobsHtml, detailHtml] = await Promise.all([
      fetch(`${baseUrl}/`).then((r) => r.text()),
      fetch(`${baseUrl}/jobs`).then((r) => r.text()),
      fetch(`${baseUrl}/jobs/smoke-job-1`).then((r) => r.text()),
    ]);

    const homeModules = await collectJsGraph(baseUrl, extractAssetUrls(homeHtml));
    const jobsModules = await collectJsGraph(baseUrl, extractAssetUrls(jobsHtml));
    const detailModules = await collectJsGraph(baseUrl, extractAssetUrls(detailHtml));

    const home = summarizeJs(homeModules);
    const jobs = summarizeJs(jobsModules);
    const detail = summarizeJs(detailModules);

    notes.push(
      `landing JS: ${(home.totalGzip / 1024).toFixed(1)} KiB gzip (animation ${(
        home.animationGzip / 1024
      ).toFixed(1)} KiB)`,
    );
    notes.push(`/jobs JS: ${(jobs.totalGzip / 1024).toFixed(1)} KiB gzip`);
    notes.push(`/jobs/smoke-job-1 JS: ${(detail.totalGzip / 1024).toFixed(1)} KiB gzip`);

    if (homeModules.size === 0) fail('Landing page loaded no JS modules; animation island missing.');
    if (home.animationUrls.length === 0) fail('Landing page loaded no GSAP/ScrollTrigger module.');
    if (home.totalGzip > BUDGETS.landingTotalJsGzipBytes) {
      fail(
        `Landing JS gzip ${(home.totalGzip / 1024).toFixed(1)} KiB exceeds budget ${
          BUDGETS.landingTotalJsGzipBytes / 1024
        } KiB.`,
      );
    }
    if (home.animationGzip > BUDGETS.landingAnimationGzipBytes) {
      fail(
        `Landing animation gzip ${(home.animationGzip / 1024).toFixed(1)} KiB exceeds budget ${
          BUDGETS.landingAnimationGzipBytes / 1024
        } KiB.`,
      );
    }

    for (const [label, html, summary] of [
      ['/jobs', jobsHtml, jobs],
      ['/jobs/smoke-job-1', detailHtml, detail],
    ]) {
      if (summary.animationGzip > BUDGETS.jobPagesAnimationBytes) {
        fail(`${label} loads animation library JS (${summary.animationUrls.join(', ')}).`);
      }
      if (html.includes('ScrollTrigger')) fail(`${label} HTML references ScrollTrigger.`);
      for (const url of home.animationUrls) {
        if (html.includes(url)) fail(`${label} HTML references landing animation asset ${url}.`);
      }
    }
  } catch (error) {
    fail(`Budget server check failed: ${error instanceof Error ? error.message : String(error)}${stderr ? `\n${stderr}` : ''}`);
  } finally {
    child.kill('SIGTERM');
    await new Promise((resolveExit) => {
      const timer = setTimeout(() => {
        child.kill('SIGKILL');
        resolveExit();
      }, 3000);
      child.once('exit', () => {
        clearTimeout(timer);
        resolveExit();
      });
    });
    mock.stop(true);
  }
}

checkSourceGuards();
await checkBuiltOutput();

for (const note of notes) console.log(`  ${note}`);
if (failures.length > 0) {
  for (const failure of failures) console.error(`  FAIL: ${failure}`);
  console.error(`Landing performance budget failed (${failures.length} issue(s)).`);
  process.exit(1);
}
console.log('Landing performance budget passed.');
