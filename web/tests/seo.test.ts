import { describe, expect, test } from 'bun:test';
import { parsePublicJob, parsePublicJobsResponse } from '../src/lib/jobs';
import {
  absoluteUrl,
  breadcrumbJsonLd,
  buildRobotsTxt,
  buildSitemapXml,
  escapeXml,
  itemListJsonLd,
  jobCanonicalUrl,
  jobPostingJsonLd,
  metaDescriptionForJob,
  serializeJsonLd,
  websiteJsonLd,
} from '../src/lib/seo';
import { RAW_JD_SENTINEL, buildSampleJobs, makeRawJob } from './fixtures/jobs';

const NOW = new Date('2026-12-19T12:00:00Z');

function parsedJobs() {
  return parsePublicJobsResponse({ jobs: buildSampleJobs() }, NOW);
}

describe('JSON-LD', () => {
  test('serializes safely against script breakout', () => {
    const serialized = serializeJsonLd({ text: '</script><script>alert(1)</script>&<>' });
    expect(serialized).not.toContain('</script>');
    expect(serialized).not.toContain('<');
    expect(serialized).toContain('\\u003c');
    expect(JSON.parse(serialized.replace(/\\u003c/g, '<'))).toBeTruthy();
  });

  test('builds JobPosting only from safe public fields', () => {
    const job = parsePublicJob(makeRawJob({ description: RAW_JD_SENTINEL }), NOW);
    expect(job).not.toBeNull();
    const url = jobCanonicalUrl('https://loker.example.test/', job?.slug ?? '');
    const jsonLd = jobPostingJsonLd(job!, url);
    expect(jsonLd).not.toBeNull();
    expect(jsonLd?.['@type']).toBe('JobPosting');
    expect(jsonLd?.title).toBe('Data Analyst');
    expect(jsonLd?.description).toBe(job?.summary);
    expect(jsonLd?.datePosted).toBe('2026-12-18');
    expect(jsonLd?.url).toBe('https://loker.example.test/jobs/data-analyst-flip-1');
    expect(jsonLd?.employmentType).toBe('FULL_TIME');
    expect(jsonLd?.hiringOrganization).toMatchObject({
      '@type': 'Organization',
      name: 'Flip',
      sameAs: 'https://flip.id',
    });
    expect(jsonLd?.jobLocation).toMatchObject({
      '@type': 'Place',
      address: { '@type': 'PostalAddress', addressLocality: 'Jakarta', addressCountry: 'ID' },
    });
    expect(jsonLd?.jobLocationType).toBeUndefined();
    expect(JSON.stringify(jsonLd)).not.toContain(RAW_JD_SENTINEL);
    expect(JSON.stringify(jsonLd)).not.toContain('description_raw');

    const remote = parsePublicJob(makeRawJob({ work_arrangement: 'remote', job_key: 44, slug: 'remote-44' }), NOW);
    const remoteLd = jobPostingJsonLd(remote!, 'https://loker.example.test/jobs/remote-44');
    expect(remoteLd?.jobLocationType).toBe('TELECOMMUTE');
    expect(remoteLd?.applicantLocationRequirements).toEqual({
      '@type': 'Country',
      name: 'Indonesia',
    });

    const unverifiedCompany = parsePublicJob(
      makeRawJob({ company_verified: false, company_domain: 'traveloka.com', job_key: 45, slug: 'trip-45' }),
      NOW,
    );
    const unverifiedLd = jobPostingJsonLd(unverifiedCompany!, 'https://loker.example.test/jobs/trip-45');
    expect((unverifiedLd?.hiringOrganization as Record<string, unknown>).sameAs).toBeUndefined();
  });

  test('rejects ineligible jobs for JobPosting', () => {
    const job = parsePublicJob(makeRawJob(), NOW)!;
    expect(jobPostingJsonLd({ ...job, verified: false }, 'https://loker.example.test/jobs/x')).toBeNull();
    expect(jobPostingJsonLd({ ...job, posted_at: 'not-a-date' }, 'https://loker.example.test/jobs/x')).toBeNull();
    expect(jobPostingJsonLd({ ...job, summary: '' }, 'https://loker.example.test/jobs/x')).toBeNull();
  });

  test('builds website, breadcrumb, and item list structured data', () => {
    const website = websiteJsonLd('https://loker.example.test');
    expect(website['@type']).toBe('WebSite');
    expect(JSON.stringify(website)).toContain('https://loker.example.test/jobs?q={search_term_string}');

    const breadcrumb = breadcrumbJsonLd(
      'https://loker.example.test',
      'https://loker.example.test/jobs/data-analyst-flip-1',
      'Data Analyst',
    );
    expect(breadcrumb['@type']).toBe('BreadcrumbList');
    expect((breadcrumb.itemListElement as unknown[]).length).toBe(3);

    const list = itemListJsonLd('https://loker.example.test', parsedJobs().slice(0, 3));
    expect(list['@type']).toBe('ItemList');
    expect((list.itemListElement as unknown[]).length).toBe(3);
    expect(JSON.stringify(list)).toContain('/jobs/data-analyst-flip-1');
  });
});

describe('sitemap and robots', () => {
  test('builds XML with escaped URLs and only active jobs', () => {
    const jobs = parsedJobs();
    const xml = buildSitemapXml(jobs, 'https://loker.example.test/');
    expect(xml.startsWith('<?xml version="1.0" encoding="UTF-8"?>')).toBe(true);
    expect(xml).toContain('<loc>https://loker.example.test/</loc>');
    expect(xml).toContain('<loc>https://loker.example.test/jobs</loc>');
    expect(xml).toContain('<loc>https://loker.example.test/jobs/data-analyst-flip-1</loc>');
    expect(xml).toContain('<lastmod>2026-12-19</lastmod>');
    expect(xml).not.toContain('closed-role-900');
    expect(escapeXml('a&b<c>"d\'')).toBe('a&amp;b&lt;c&gt;&quot;d&apos;');

    const filtered = buildSitemapXml(
      [{ ...jobs[0], slug: 'a&b', verified: false }],
      'https://loker.example.test',
    );
    expect(filtered).not.toContain('a&amp;b');
  });

  test('writes robots.txt pointing at sitemap and blocking API/metrics', () => {
    const robots = buildRobotsTxt('https://loker.example.test/');
    expect(robots).toContain('Disallow: /api/');
    expect(robots).toContain('Disallow: /metrics');
    expect(robots).toContain('Sitemap: https://loker.example.test/sitemap.xml');
    expect(robots).toContain('Allow: /');
  });
});

describe('SEO metadata helpers', () => {
  test('builds absolute canonical url and bounded meta description', () => {
    expect(absoluteUrl('https://loker.example.test/', '/jobs')).toBe(
      'https://loker.example.test/jobs',
    );
    expect(jobCanonicalUrl('https://loker.example.test', 'data-analyst-flip-1')).toBe(
      'https://loker.example.test/jobs/data-analyst-flip-1',
    );
    const job = parsedJobs().find((item) => item.slug === 'data-analyst-flip-1')!;
    const description = metaDescriptionForJob(job);
    expect(description.length).toBeLessThanOrEqual(160);
    expect(description).toContain('Data Analyst at Flip');
    expect(description).not.toContain(RAW_JD_SENTINEL);
  });
});
