#!/usr/bin/env bun
/**
 * Bounded load/performance smoke for Loker key endpoints.
 *
 * Usage:
 *   bun qa/scripts/load-smoke.mjs \
 *     --web http://127.0.0.1:4321 --api http://127.0.0.1:8080 --ai http://127.0.0.1:8082 \
 *     [--requests 40] [--concurrency 8] [--json qa/reports/load-smoke.json]
 *
 * No external services are contacted unless their base URL is supplied. Budgets
 * come from qa/perf_thresholds.json. Missing base URLs are skipped explicitly.
 */
import { readFileSync, mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';

const ROOT = resolve(import.meta.dir, '..', '..');
const thresholds = JSON.parse(readFileSync(resolve(ROOT, 'qa/perf_thresholds.json'), 'utf8'));

function arg(name, fallback = '') {
  const index = process.argv.indexOf(`--${name}`);
  if (index === -1) return fallback;
  return process.argv[index + 1] ?? fallback;
}

function intArg(name, fallback) {
  const raw = arg(name, '');
  const value = Number.parseInt(raw, 10);
  return Number.isFinite(value) && value > 0 ? value : fallback;
}

const requestsPerEndpoint = intArg('requests', 30);
const concurrency = Math.max(1, intArg('concurrency', 6));
const jsonOut = arg('json', '');
const web = arg('web', '').replace(/\/+$/, '');
const api = arg('api', '').replace(/\/+$/, '');
const ai = arg('ai', '').replace(/\/+$/, '');

const targets = [];
if (web) {
  targets.push(
    { label: 'web /', url: `${web}/` },
    { label: 'web /jobs', url: `${web}/jobs` },
    { label: 'web /jobs/data-analyst-flip-1', url: `${web}/jobs/data-analyst-flip-1` },
    { label: 'web /healthz', url: `${web}/healthz` },
  );
}
if (api) {
  targets.push(
    { label: 'api /healthz', url: `${api}/healthz` },
    { label: 'api /v1/jobs?limit=20', url: `${api}/v1/jobs?limit=20` },
    { label: 'api /metrics', url: `${api}/metrics` },
  );
}
if (ai) {
  targets.push(
    { label: 'ai /healthz', url: `${ai}/healthz` },
    { label: 'ai /api/v1/ai/ping', url: `${ai}/api/v1/ai/ping` },
    { label: 'ai /metrics', url: `${ai}/metrics` },
  );
}

if (targets.length === 0) {
  console.error('No targets supplied. Pass --web, --api, and/or --ai base URLs.');
  process.exit(2);
}

function percentile(values, p) {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(sorted.length - 1, Math.ceil((p / 100) * sorted.length) - 1);
  return sorted[Math.max(0, index)];
}

const budget = thresholds.loadSmoke;
const failures = [];
const results = [];

for (const target of targets) {
  const latencies = [];
  let errors = 0;
  let status = 0;
  let next = 0;
  const started = performance.now();
  async function worker() {
    while (next < requestsPerEndpoint) {
      next += 1;
      const begin = performance.now();
      try {
        const response = await fetch(target.url, {
          headers: { accept: 'text/html,application/json' },
          signal: AbortSignal.timeout(budget.timeoutMs),
          redirect: 'manual',
        });
        status = response.status;
        await response.arrayBuffer();
        if (response.status >= 400) errors += 1;
      } catch {
        errors += 1;
      } finally {
        latencies.push(performance.now() - begin);
      }
    }
  }
  await Promise.all(
    Array.from({ length: Math.min(concurrency, requestsPerEndpoint) }, () => worker()),
  );
  const elapsed = performance.now() - started;
  const p50 = percentile(latencies, 50);
  const p95 = percentile(latencies, 95);
  const p99 = percentile(latencies, 99);
  const errorRate = errors / latencies.length;
  const result = {
    target: target.label,
    requests: latencies.length,
    concurrency,
    errors,
    error_rate: Number(errorRate.toFixed(4)),
    status,
    rps: Number((latencies.length / (elapsed / 1000)).toFixed(1)),
    p50_ms: Number(p50.toFixed(1)),
    p95_ms: Number(p95.toFixed(1)),
    p99_ms: Number(p99.toFixed(1)),
    duration_ms: Number(elapsed.toFixed(1)),
  };
  results.push(result);
  console.log(
    `${target.label}: status=${status} p50=${result.p50_ms}ms p95=${result.p95_ms}ms ` +
      `p99=${result.p99_ms}ms errors=${result.error_rate} rps=${result.rps}`,
  );
  if (result.error_rate > budget.maxErrorRate) {
    failures.push(`${target.label}: error_rate ${result.error_rate} > ${budget.maxErrorRate}`);
  }
  if (result.p95_ms > budget.maxP95Ms) {
    failures.push(`${target.label}: p95 ${result.p95_ms}ms > ${budget.maxP95Ms}ms`);
  }
  if (result.status === 0 || result.status >= 500) {
    failures.push(`${target.label}: unexpected status ${result.status}`);
  }
}

const report = {
  generated_at: new Date().toISOString(),
  requests_per_endpoint: requestsPerEndpoint,
  concurrency,
  thresholds: budget,
  results,
  passed: failures.length === 0,
  failures,
};

if (jsonOut) {
  const outputPath = resolve(ROOT, jsonOut);
  mkdirSync(dirname(outputPath), { recursive: true });
  writeFileSync(outputPath, `${JSON.stringify(report, null, 2)}\n`);
}

if (!report.passed) {
  for (const failure of failures) console.error(`FAIL: ${failure}`);
  process.exit(1);
}
console.log('Load smoke passed.');
