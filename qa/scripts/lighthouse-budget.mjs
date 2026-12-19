#!/usr/bin/env bun
/**
 * Validate Lighthouse JSON reports for landing and jobs against qa/perf_thresholds.json.
 *
 * Usage:
 *   bun qa/scripts/lighthouse-budget.mjs --landing /tmp/lh-landing.json --jobs /tmp/lh-jobs.json
 *   bun qa/scripts/lighthouse-budget.mjs --landing /tmp/lh-landing.json   # only landing
 */
import { readFileSync, mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';

const ROOT = resolve(import.meta.dir, '..', '..');
const thresholds = JSON.parse(readFileSync(resolve(ROOT, 'qa/perf_thresholds.json'), 'utf8')).lighthouse;

function arg(name) {
  const index = process.argv.indexOf(`--${name}`);
  return index === -1 ? '' : (process.argv[index + 1] ?? '');
}

function categoryScore(report, key) {
  const score = report?.categories?.[key]?.score;
  return typeof score === 'number' ? Math.round(score * 100) : 0;
}

function auditValue(report, key) {
  const value = report?.audits?.[key]?.numericValue;
  return typeof value === 'number' ? value : Number.NaN;
}

const inputs = {
  landing: arg('landing'),
  jobs: arg('jobs'),
};
const failures = [];
const results = {};
for (const [route, reportPath] of Object.entries(inputs)) {
  if (!reportPath) continue;
  const report = JSON.parse(readFileSync(resolve(reportPath), 'utf8'));
  const budget = thresholds[route];
  if (!budget) {
    failures.push(`${route}: no budget configured`);
    continue;
  }
  const scores = {
    performance: categoryScore(report, 'performance'),
    accessibility: categoryScore(report, 'accessibility'),
    'best-practices': categoryScore(report, 'best-practices'),
    seo: categoryScore(report, 'seo'),
  };
  const lcpMs = auditValue(report, 'largest-contentful-paint');
  const cls = auditValue(report, 'cumulative-layout-shift');
  results[route] = { ...scores, lcpMs: Number.isFinite(lcpMs) ? Math.round(lcpMs) : null, cls: Number.isFinite(cls) ? Number(cls.toFixed(4)) : null };
  for (const key of ['performance', 'accessibility', 'best-practices', 'seo']) {
    if (scores[key] < budget[key]) {
      failures.push(`${route}: ${key} ${scores[key]} < ${budget[key]}`);
    }
  }
  if (!(lcpMs <= budget.lcpMs)) {
    failures.push(`${route}: LCP ${results[route].lcpMs}ms > ${budget.lcpMs}ms`);
  }
  if (!(cls <= budget.cls)) {
    failures.push(`${route}: CLS ${results[route].cls} > ${budget.cls}`);
  }
  console.log(
    `${route}: perf=${scores.performance} a11y=${scores.accessibility} ` +
      `bp=${scores['best-practices']} seo=${scores.seo} LCP=${results[route].lcpMs}ms CLS=${results[route].cls}`,
  );
}

if (Object.keys(results).length === 0) {
  console.error('No Lighthouse reports supplied. Pass --landing and/or --jobs JSON paths.');
  process.exit(2);
}

const jsonOut = arg('json');
if (jsonOut) {
  const outputPath = resolve(ROOT, jsonOut);
  mkdirSync(dirname(outputPath), { recursive: true });
  writeFileSync(
    outputPath,
    `${JSON.stringify({ generated_at: new Date().toISOString(), thresholds, results, passed: failures.length === 0, failures }, null, 2)}\n`,
  );
}

if (failures.length > 0) {
  for (const failure of failures) console.error(`FAIL: ${failure}`);
  process.exit(1);
}
console.log('Lighthouse budgets passed.');
