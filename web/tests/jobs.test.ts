import { describe, expect, test } from 'bun:test';
import {
  buildJobsCanonicalUrl,
  buildJobsPath,
  companyInitials,
  filterAndSortJobs,
  formatDate,
  hasActiveFilters,
  isHttpUrl,
  isSafeSlug,
  paginateJobs,
  paginationItems,
  parseJobQuery,
  parsePublicJob,
  parsePublicJobsResponse,
  roleFamilyLabel,
  similarJobs,
  sourceLabel,
  type JobQuery,
  type PublicJob,
} from '../src/lib/jobs';
import {
  BROKEN_APPLY_TITLE,
  CLOSED_TITLE,
  RAW_JD_SENTINEL,
  STALE_TITLE,
  buildSampleJobs,
  makeRawJob,
} from './fixtures/jobs';

const NOW = new Date('2026-12-19T12:00:00Z');

function parseAll(): PublicJob[] {
  return parsePublicJobsResponse({ jobs: buildSampleJobs() }, NOW);
}

function defaultQuery(overrides: Partial<JobQuery> = {}): JobQuery {
  return {
    q: '',
    location: '',
    work: '',
    role_family: '',
    level: '',
    employment_type: '',
    sort: 'recent',
    page: 1,
    ...overrides,
  };
}

describe('public job contract parsing', () => {
  test('whitelists safe fields and drops raw JD fields', () => {
    const parsed = parsePublicJob(makeRawJob({ description: RAW_JD_SENTINEL }), NOW);
    expect(parsed).not.toBeNull();
    expect(parsed?.title).toBe('Data Analyst');
    expect(parsed?.company).toBe('Flip');
    expect(parsed?.apply_url).toBe('https://flip.id/careers/data-analyst-1');
    expect(parsed?.skill_tags).toEqual(['sql', 'python', 'bigquery', 'looker studio']);
    expect(JSON.stringify(parsed)).not.toContain(RAW_JD_SENTINEL);
    expect(JSON.stringify(parsed)).not.toContain('description');
    expect(Object.keys(parsed ?? {})).not.toContain('description');
  });

  test('suppresses unverified company metadata and normalizes unsafe values', () => {
    const parsed = parsePublicJob(
      makeRawJob({
        company_verified: false,
        company_domain: 'Example.CO.ID',
        company_logo_url: 'http://insecure.example.test/logo.svg',
        work_arrangement: 'weird',
        employment_type: 'gig',
        level: 'principal',
        role_family: '',
        skill_tags: ['SQL', 'SQL', '  python  ', '', 123 as unknown as string],
        salary_display: '',
        salary_currency: 'idr',
      }),
      NOW,
    );
    expect(parsed).not.toBeNull();
    expect(parsed?.company_domain).toBeNull();
    expect(parsed?.company_logo_url).toBeNull();
    expect(parsed?.company_verified).toBe(false);
    expect(parsed?.work_arrangement).toBe('unknown');
    expect(parsed?.employment_type).toBe('unspecified');
    expect(parsed?.level).toBeNull();
    expect(parsed?.role_family).toBeNull();
    expect(parsed?.skill_tags).toEqual(['SQL', 'python']);
    expect(parsed?.salary_display).toBe('Not disclosed');
    expect(parsed?.salary_currency).toBe('IDR');
  });

  test('accepts valid verified company metadata', () => {
    const parsed = parsePublicJob(
      makeRawJob({ company_domain: 'Example.ID', company_logo_url: 'https://cdn.example.test/logo.png' }),
      NOW,
    );
    expect(parsed?.company_domain).toBe('example.id');
    expect(parsed?.company_logo_url).toBe('https://cdn.example.test/logo.png');
    expect(parsed?.company_verified).toBe(true);
  });

  test('rejects unverified, closed, stale, and malformed rows', () => {
    expect(parsePublicJob(makeRawJob({ verified: false }), NOW)).toBeNull();
    expect(parsePublicJob(makeRawJob({ status: 'closed' }), NOW)).toBeNull();
    expect(parsePublicJob(makeRawJob({ expires_at: '2026-12-18T00:00:00Z' }), NOW)).toBeNull();
    expect(parsePublicJob(makeRawJob({ verified: false, title: CLOSED_TITLE }), NOW)).toBeNull();
    expect(parsePublicJob(makeRawJob({ expires_at: '2000-01-01T00:00:00Z', title: STALE_TITLE }), NOW)).toBeNull();
    expect(parsePublicJob(makeRawJob({ apply_url: 'javascript:alert(1)' }), NOW)).toBeNull();
    expect(parsePublicJob(makeRawJob({ apply_url: 'https://example.test/a b' }), NOW)).toBeNull();
    expect(parsePublicJob(makeRawJob({ slug: '../escape' }), NOW)).toBeNull();
    expect(parsePublicJob(makeRawJob({ title: '  ' }), NOW)).toBeNull();
    expect(parsePublicJob(makeRawJob({ summary: '' }), NOW)).toBeNull();
    expect(parsePublicJob(makeRawJob({ posted_at: 'not-a-date' }), NOW)).toBeNull();
    expect(parsePublicJob({ ...makeRawJob(), job_key: '1' }, NOW)).toBeNull();
    expect(parsePublicJob(null, NOW)).toBeNull();
    expect(parsePublicJob([], NOW)).toBeNull();
  });

  test('parses list response and hides invalid rows', () => {
    const jobs = parseAll();
    expect(jobs.length).toBe(16);
    const titles = jobs.map((job) => job.title);
    expect(titles).not.toContain(CLOSED_TITLE);
    expect(titles).not.toContain(STALE_TITLE);
    expect(titles).not.toContain(BROKEN_APPLY_TITLE);
    expect(parsePublicJobsResponse({ jobs: 'nope' }, NOW)).toEqual([]);
    expect(parsePublicJobsResponse(null, NOW)).toEqual([]);
  });
});

describe('query parsing and URLs', () => {
  test('parses valid params with defaults for bad values', () => {
    const params = new URLSearchParams({
      q: '  data analyst ',
      location: ' Jakarta ',
      work: 'remote',
      role_family: 'DATA_AI',
      level: 'senior',
      employment_type: 'full_time',
      sort: 'salary_desc',
      page: '3',
    });
    expect(parseJobQuery(params)).toEqual({
      q: 'data analyst',
      location: 'Jakarta',
      work: 'remote',
      role_family: 'data_ai',
      level: 'senior',
      employment_type: 'full_time',
      sort: 'salary_desc',
      page: 3,
    });

    const bad = parseJobQuery(
      new URLSearchParams({
        work: 'spaceship',
        role_family: '../bad',
        level: 'boss',
        employment_type: 'gig',
        sort: 'random',
        page: '-2',
      }),
    );
    expect(bad).toEqual({
      q: '',
      location: '',
      work: '',
      role_family: '',
      level: '',
      employment_type: '',
      sort: 'recent',
      page: 1,
    });
  });

  test('builds clean filter and pagination URLs', () => {
    const query = defaultQuery({ q: 'risk analyst', work: 'remote', page: 2 });
    expect(buildJobsPath(query)).toBe('/jobs?q=risk+analyst&work=remote&page=2');
    expect(buildJobsPath(query, { page: 1 })).toBe('/jobs?q=risk+analyst&work=remote');
    expect(buildJobsPath(defaultQuery())).toBe('/jobs');
    expect(buildJobsCanonicalUrl(query, 2, 'https://loker.example.test/')).toBe(
      'https://loker.example.test/jobs?q=risk+analyst&work=remote&page=2',
    );
    expect(hasActiveFilters(defaultQuery())).toBe(false);
    expect(hasActiveFilters(defaultQuery({ page: 3 }))).toBe(false);
    expect(hasActiveFilters(defaultQuery({ sort: 'verified' }))).toBe(true);
  });
});

describe('filtering, sorting, pagination', () => {
  test('filters by location, work, role family, level, employment type, and search', () => {
    const jobs = parseAll();

    const remote = filterAndSortJobs(jobs, defaultQuery({ work: 'remote' }));
    expect(remote.length).toBeGreaterThan(0);
    expect(remote.every((job) => job.work_arrangement === 'remote')).toBe(true);

    const jakarta = filterAndSortJobs(jobs, defaultQuery({ location: 'jakarta' }));
    expect(jakarta.length).toBeGreaterThan(0);
    expect(jakarta.every((job) => job.location.toLowerCase().includes('jakarta'))).toBe(true);

    const entryRisk = filterAndSortJobs(
      jobs,
      defaultQuery({ role_family: 'risk_aml', level: 'entry' }),
    );
    expect(entryRisk.length).toBeGreaterThan(0);
    expect(entryRisk.every((job) => job.role_family === 'risk_aml' && job.level === 'entry')).toBe(true);

    const contract = filterAndSortJobs(jobs, defaultQuery({ employment_type: 'contract' }));
    expect(contract).toHaveLength(1);
    expect(contract[0].slug).toBe('junior-analytics-engineer-mekari-3');

    const skillSearch = filterAndSortJobs(jobs, defaultQuery({ q: 'sql aml' }));
    expect(skillSearch.some((job) => job.slug === 'senior-risk-analyst-bank-jago-2')).toBe(true);
    expect(skillSearch.every((job) => job.verified)).toBe(true);

    const companySearch = filterAndSortJobs(jobs, defaultQuery({ q: 'mekari' }));
    expect(companySearch).toHaveLength(1);
    expect(companySearch[0].company).toBe('Mekari');

    expect(
      filterAndSortJobs(jobs, defaultQuery({ q: 'no-such-role-xyz' })),
    ).toHaveLength(0);
  });

  test('sorts by newest, recently verified, and highest salary', () => {
    const jobs = parseAll();
    const newest = filterAndSortJobs(jobs, defaultQuery({ sort: 'recent' }));
    expect(newest[0].slug).toBe('data-analyst-flip-1');
    for (let i = 1; i < newest.length; i += 1) {
      expect(Date.parse(newest[i - 1].posted_at)).toBeGreaterThanOrEqual(
        Date.parse(newest[i].posted_at),
      );
    }

    const verified = filterAndSortJobs(jobs, defaultQuery({ sort: 'verified' }));
    for (let i = 1; i < verified.length; i += 1) {
      expect(Date.parse(verified[i - 1].last_verified_at)).toBeGreaterThanOrEqual(
        Date.parse(verified[i].last_verified_at),
      );
    }

    const salary = filterAndSortJobs(jobs, defaultQuery({ sort: 'salary_desc' }));
    expect(salary[0].slug).toBe('senior-risk-analyst-bank-jago-2');
    expect(salary[salary.length - 1].salary_max).toBeNull();
  });

  test('paginates deterministically and clamps out-of-range pages', () => {
    const jobs = parseAll();
    const filtered = filterAndSortJobs(jobs, defaultQuery());
    const first = paginateJobs(filtered, defaultQuery({ page: 1 }));
    expect(first.jobs).toHaveLength(12);
    expect(first.totalItems).toBe(16);
    expect(first.totalPages).toBe(2);
    expect(first.startIndex).toBe(1);
    expect(first.endIndex).toBe(12);

    const second = paginateJobs(filtered, defaultQuery({ page: 2 }));
    expect(second.jobs).toHaveLength(4);
    expect(second.startIndex).toBe(13);
    expect(second.endIndex).toBe(16);

    const beyond = paginateJobs(filtered, defaultQuery({ page: 99 }));
    expect(beyond.page).toBe(2);
    expect(beyond.jobs).toHaveLength(4);

    const empty = paginateJobs([], defaultQuery({ page: 4 }));
    expect(empty).toMatchObject({ page: 1, totalPages: 1, totalItems: 0, jobs: [] });
  });

  test('builds compact pagination ranges', () => {
    expect(paginationItems(1, 3)).toEqual([1, 2, 3]);
    expect(paginationItems(1, 10)).toEqual([1, 2, 'ellipsis', 10]);
    expect(paginationItems(5, 10)).toEqual([1, 'ellipsis', 4, 5, 6, 'ellipsis', 10]);
    expect(paginationItems(10, 10)).toEqual([1, 'ellipsis', 9, 10]);
  });
});

describe('similar jobs and helpers', () => {
  test('ranks same role family and skill overlap first, excluding target slug', () => {
    const jobs = parseAll();
    const target = jobs.find((job) => job.slug === 'data-analyst-flip-1');
    expect(target).toBeDefined();
    const similar = similarJobs(target ?? null, jobs, 3);
    expect(similar).toHaveLength(3);
    expect(similar.every((job) => job.slug !== target?.slug)).toBe(true);
    expect(similar.every((job) => job.verified)).toBe(true);
    expect(similar[0].role_family).toBe('data_ai');

    const fallback = similarJobs(null, jobs, 2);
    expect(fallback).toHaveLength(2);
    expect(fallback[0].slug).toBe('data-analyst-flip-1');
  });

  test('formats labels, dates, avatars, and validates URLs/slugs', () => {
    expect(roleFamilyLabel('data_ai')).toBe('Data & AI');
    expect(roleFamilyLabel('custom_family')).toBe('Custom Family');
    expect(roleFamilyLabel(null)).toBe('Other');
    expect(sourceLabel('techinasia')).toBe('Tech in Asia');
    expect(sourceLabel('company-careers')).toBe('Company Careers');
    expect(formatDate('2026-12-19T02:15:00Z')).toBe('19 Dec 2026');
    expect(companyInitials('PT Bank Jago')).toBe('BJ');
    expect(isHttpUrl('https://example.test/jobs/1')).toBe(true);
    expect(isHttpUrl('http://example.test/jobs/1')).toBe(true);
    expect(isHttpUrl('javascript:alert(1)')).toBe(false);
    expect(isHttpUrl('ftp://example.test')).toBe(false);
    expect(isSafeSlug('data-analyst-7')).toBe(true);
    expect(isSafeSlug('../etc/passwd')).toBe(false);
    expect(isSafeSlug('')).toBe(false);
  });
});
