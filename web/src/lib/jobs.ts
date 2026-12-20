export const PAGE_SIZE = 12;
export const JOB_LIST_LIMIT = 100;

export const WORK_ARRANGEMENTS = ['remote', 'hybrid', 'onsite', 'unknown'] as const;
export type WorkArrangement = (typeof WORK_ARRANGEMENTS)[number];

export const EMPLOYMENT_TYPES = [
  'full_time',
  'part_time',
  'contract',
  'temporary',
  'freelance',
  'internship',
  'unspecified',
] as const;
export type EmploymentType = (typeof EMPLOYMENT_TYPES)[number];

export const LEVELS = ['internship', 'entry', 'mid', 'senior', 'lead'] as const;
export type JobLevel = (typeof LEVELS)[number];

export const SORT_OPTIONS = ['recent', 'verified', 'salary_desc'] as const;
export type SortOption = (typeof SORT_OPTIONS)[number];

export const WORK_LABELS: Record<WorkArrangement, string> = {
  remote: 'Remote',
  hybrid: 'Hybrid',
  onsite: 'On-site',
  unknown: 'Not specified',
};

export const EMPLOYMENT_LABELS: Record<EmploymentType, string> = {
  full_time: 'Full-time',
  part_time: 'Part-time',
  contract: 'Contract',
  temporary: 'Temporary',
  freelance: 'Freelance',
  internship: 'Internship',
  unspecified: 'Unspecified',
};

export const LEVEL_LABELS: Record<JobLevel, string> = {
  internship: 'Internship',
  entry: 'Entry level',
  mid: 'Mid level',
  senior: 'Senior',
  lead: 'Lead',
};

export const ROLE_FAMILY_LABELS: Record<string, string> = {
  data_ai: 'Data & AI',
  risk_aml: 'Finance, Risk & AML',
  programs: 'Programs',
  finance_audit: 'Finance & Audit',
};

export const SORT_LABELS: Record<SortOption, string> = {
  recent: 'Newest first',
  verified: 'Recently verified',
  salary_desc: 'Highest salary',
};

export interface PublicJob {
  job_key: number;
  slug: string;
  cluster_key: string;
  title: string;
  company: string;
  company_domain: string | null;
  company_logo_url: string | null;
  company_verified: boolean;
  location: string;
  work_arrangement: WorkArrangement;
  employment_type: EmploymentType;
  salary_min: number | null;
  salary_max: number | null;
  salary_currency: string | null;
  salary_display: string;
  role_family: string | null;
  level: JobLevel | null;
  summary: string;
  skill_tags: string[];
  apply_url: string;
  source: string;
  verified: boolean;
  last_verified_at: string;
  posted_at: string;
}

export interface JobsResponse {
  jobs: unknown[];
  count?: number;
}

export type ClosedJobStatus = 'closed' | 'stale' | 'zombie';

export interface JobTombstone {
  job_key: number;
  slug: string;
  status: ClosedJobStatus;
  status_reason: string | null;
  title: string;
  company: string;
  location: string;
  last_checked_at: string | null;
  last_verified_at: string | null;
  expires_at: string | null;
  apply_disabled: true;
}

export interface JobQuery {
  q: string;
  location: string;
  work: WorkArrangement | '';
  role_family: string;
  level: JobLevel | '';
  employment_type: EmploymentType | '';
  sort: SortOption;
  page: number;
}

export interface PaginatedJobs {
  jobs: PublicJob[];
  page: number;
  totalPages: number;
  totalItems: number;
  startIndex: number;
  endIndex: number;
}

const DOMAIN_RE = /^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}$/;
const SLUG_RE = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;
const ROLE_FAMILY_RE = /^[a-z][a-z0-9_]{0,40}$/;


export function isSafeSlug(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    value.length > 0 &&
    value.length <= 200 &&
    SLUG_RE.test(value) &&
    !value.includes('..')
  );
}

export function isHttpUrl(value: unknown): value is string {
  if (typeof value !== 'string' || !value || /\s/.test(value)) return false;
  try {
    const url = new URL(value);
    return url.protocol === 'http:' || url.protocol === 'https:';
  } catch {
    return false;
  }
}

export function isHttpsUrl(value: unknown): value is string {
  return isHttpUrl(value) && value.startsWith('https://');
}

function nonEmptyString(value: unknown): string | null {
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function optionalString(value: unknown): string | null {
  return typeof value === 'string' && value.trim().length > 0 ? value.trim() : null;
}

function nullableNumber(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  return null;
}

function parseDate(value: unknown): string | null {
  if (typeof value !== 'string' || !value.trim()) return null;
  const parsed = Date.parse(value);
  if (Number.isNaN(parsed)) return null;
  const date = new Date(parsed);
  if (date.getUTCFullYear() < 2000 || date.getUTCFullYear() > 2100) return null;
  return date.toISOString();
}

function normalizeEnum<T extends string>(value: unknown, allowed: readonly T[], fallback: T): T {
  return typeof value === 'string' && (allowed as readonly string[]).includes(value)
    ? (value as T)
    : fallback;
}

/**
 * Whitelist documented public_job fields. Any extra/raw JD field returned by an
 * upstream (for example `description`) is dropped here and never reaches a page.
 */
export function parsePublicJob(raw: unknown, now = new Date()): PublicJob | null {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) return null;

  if (Reflect.get(raw, 'verified') !== true) return null;
  const status = Reflect.get(raw, 'status');
  if (typeof status === 'string' && status.toLowerCase() !== 'active') return null;
  const expiresAt = Reflect.get(raw, 'expires_at');
  if (typeof expiresAt === 'string') {
    const expires = Date.parse(expiresAt);
    if (!Number.isNaN(expires) && expires <= now.getTime()) return null;
  }

  const slug = nonEmptyString(Reflect.get(raw, 'slug'));
  const title = nonEmptyString(Reflect.get(raw, 'title'));
  const company = nonEmptyString(Reflect.get(raw, 'company'));
  const location = nonEmptyString(Reflect.get(raw, 'location'));
  const summary = nonEmptyString(Reflect.get(raw, 'summary'));
  const applyUrl = Reflect.get(raw, 'apply_url');
  const source = nonEmptyString(Reflect.get(raw, 'source'));
  const lastVerifiedAt = parseDate(Reflect.get(raw, 'last_verified_at'));
  const postedAt = parseDate(Reflect.get(raw, 'posted_at'));
  const jobKey = Reflect.get(raw, 'job_key');

  if (
    !slug ||
    !isSafeSlug(slug) ||
    !title ||
    !company ||
    !location ||
    !summary ||
    !isHttpUrl(applyUrl) ||
    !source ||
    !lastVerifiedAt ||
    !postedAt ||
    typeof jobKey !== 'number' ||
    !Number.isFinite(jobKey)
  ) {
    return null;
  }

  const companyVerified = Reflect.get(raw, 'company_verified') === true;
  const domainRaw = companyVerified ? optionalString(Reflect.get(raw, 'company_domain'))?.toLowerCase() ?? null : null;
  const companyDomain = domainRaw && DOMAIN_RE.test(domainRaw) ? domainRaw : null;
  const logoRaw = Reflect.get(raw, 'company_logo_url');
  const companyLogoUrl = companyVerified && isHttpsUrl(logoRaw) ? logoRaw : null;

  const rawSkillTags = Reflect.get(raw, 'skill_tags');
  const skillTags = Array.isArray(rawSkillTags)
    ? [
        ...new Set(
          rawSkillTags
            .map((tag) => (typeof tag === 'string' ? tag.trim() : ''))
            .filter((tag) => tag.length > 0),
        ),
      ]
    : [];

  const salaryCurrency = optionalString(Reflect.get(raw, 'salary_currency'))?.toUpperCase() ?? null;
  const roleFamilyRaw = optionalString(Reflect.get(raw, 'role_family'));
  const roleFamily =
    roleFamilyRaw && ROLE_FAMILY_RE.test(roleFamilyRaw) ? roleFamilyRaw : null;
  const levelRaw = optionalString(Reflect.get(raw, 'level'));

  return {
    job_key: jobKey,
    slug,
    cluster_key: nonEmptyString(Reflect.get(raw, 'cluster_key')) ?? slug,
    title,
    company,
    company_domain: companyDomain,
    company_logo_url: companyLogoUrl,
    company_verified: companyVerified,
    location,
    work_arrangement: normalizeEnum(Reflect.get(raw, 'work_arrangement'), WORK_ARRANGEMENTS, 'unknown'),
    employment_type: normalizeEnum(
      Reflect.get(raw, 'employment_type'),
      EMPLOYMENT_TYPES,
      'unspecified',
    ),
    salary_min: nullableNumber(Reflect.get(raw, 'salary_min')),
    salary_max: nullableNumber(Reflect.get(raw, 'salary_max')),
    salary_currency: salaryCurrency,
    salary_display: nonEmptyString(Reflect.get(raw, 'salary_display')) ?? 'Not disclosed',
    role_family: roleFamily,
    level: levelRaw && (LEVELS as readonly string[]).includes(levelRaw) ? (levelRaw as JobLevel) : null,
    summary,
    skill_tags: skillTags,
    apply_url: applyUrl,
    source,
    verified: true,
    last_verified_at: lastVerifiedAt,
    posted_at: postedAt,
  };
}

export function parseJobTombstone(raw: unknown): JobTombstone | null {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) return null;
  const jobKey = Reflect.get(raw, 'job_key');
  const slug = nonEmptyString(Reflect.get(raw, 'slug'));
  const statusRaw = Reflect.get(raw, 'status');
  const status =
    statusRaw === 'closed' || statusRaw === 'stale' || statusRaw === 'zombie'
      ? statusRaw
      : null;
  if (
    typeof jobKey !== 'number' ||
    !Number.isFinite(jobKey) ||
    !slug ||
    !isSafeSlug(slug) ||
    !status
  ) {
    return null;
  }
  const lastChecked =
    parseDate(Reflect.get(raw, 'last_checked_at')) ?? parseDate(Reflect.get(raw, 'last_verified_at'));
  return {
    job_key: jobKey,
    slug,
    status,
    status_reason: optionalString(Reflect.get(raw, 'status_reason')),
    title: nonEmptyString(Reflect.get(raw, 'title')) ?? 'Closed job',
    company: nonEmptyString(Reflect.get(raw, 'company')) ?? '',
    location: nonEmptyString(Reflect.get(raw, 'location')) ?? '',
    last_checked_at: lastChecked,
    last_verified_at: parseDate(Reflect.get(raw, 'last_verified_at')),
    expires_at: parseDate(Reflect.get(raw, 'expires_at')),
    apply_disabled: true,
  };
}

export function parsePublicJobsResponse(raw: unknown, now = new Date()): PublicJob[] {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) return [];
  const items = Reflect.get(raw, 'jobs');
  if (!Array.isArray(items)) return [];
  const parsed: PublicJob[] = [];
  for (const item of items) {
    const job = parsePublicJob(item, now);
    if (job) parsed.push(job);
  }
  return parsed;
}


export function roleFamilyLabel(value: string | null | undefined): string {
  if (!value) return 'Other';
  return ROLE_FAMILY_LABELS[value] ?? value.replace(/[_-]+/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

export function sourceLabel(value: string): string {
  const known: Record<string, string> = {
    linkedin: 'LinkedIn',
    glints: 'Glints',
    kalibrr: 'Kalibrr',
    techinasia: 'Tech in Asia',
    kitalulus: 'Kitalulus',
    jobstreet: 'JobStreet',
    indeed: 'Indeed',
    company_careers: 'Company Careers',
  };
  const key = value.trim().toLowerCase().replace(/\s+/g, '_');
  if (known[key]) return known[key];
  return value
    .trim()
    .replace(/[_-]+/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

export function formatDate(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return new Intl.DateTimeFormat('en-GB', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  }).format(date);
}

export function companyInitials(company: string): string {
  const cleaned = company
    .trim()
    .replace(/^PT\s+/i, '')
    .replace(/[^a-zA-Z0-9\s]/g, ' ')
    .trim();
  const parts = cleaned.split(/\s+/).filter(Boolean);
  if (parts.length === 0) return 'CO';
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[1][0]).toUpperCase();
}

export function companyPalette(company: string): string {
  const palettes = [
    'bg-[#EEF2FF] text-[#3730A3] border-[#C7D2FE]',
    'bg-[#F0F9FF] text-[#075985] border-[#BAE6FD]',
    'bg-[#ECFDF5] text-[#065F46] border-[#A7F3D0]',
    'bg-[#F5F3FF] text-[#5B21B6] border-[#DDD6FE]',
    'bg-[#ECFEFF] text-[#155E75] border-[#A5F3FC]',
    'bg-[#F1F5F9] text-[#334155] border-[#CBD5E1]',
  ];
  let hash = 0;
  const trimmed = company.trim();
  for (let i = 0; i < trimmed.length; i += 1) {
    hash = (hash * 31 + trimmed.charCodeAt(i)) >>> 0;
  }
  return palettes[hash % palettes.length];
}

export function parseJobQuery(searchParams: URLSearchParams): JobQuery {
  const q = (searchParams.get('q') ?? '').trim().slice(0, 120);
  const location = (searchParams.get('location') ?? '').trim().slice(0, 120);
  const workRaw = (searchParams.get('work') ?? '').trim();
  const work = (WORK_ARRANGEMENTS as readonly string[]).includes(workRaw)
    ? (workRaw as WorkArrangement)
    : '';
  const roleFamilyRaw = (searchParams.get('role_family') ?? '').trim().toLowerCase();
  const role_family = ROLE_FAMILY_RE.test(roleFamilyRaw) ? roleFamilyRaw : '';
  const levelRaw = (searchParams.get('level') ?? '').trim();
  const level = (LEVELS as readonly string[]).includes(levelRaw) ? (levelRaw as JobLevel) : '';
  const employmentRaw = (searchParams.get('employment_type') ?? '').trim();
  const employment_type = (EMPLOYMENT_TYPES as readonly string[]).includes(employmentRaw)
    ? (employmentRaw as EmploymentType)
    : '';
  const sortRaw = (searchParams.get('sort') ?? '').trim();
  const sort = (SORT_OPTIONS as readonly string[]).includes(sortRaw)
    ? (sortRaw as SortOption)
    : 'recent';
  const pageRaw = Number.parseInt(searchParams.get('page') ?? '1', 10);
  const page = Number.isFinite(pageRaw) && pageRaw > 0 && pageRaw <= 10000 ? pageRaw : 1;
  return { q, location, work, role_family, level, employment_type, sort, page };
}

export function hasActiveFilters(query: JobQuery): boolean {
  return Boolean(
    query.q ||
      query.location ||
      query.work ||
      query.role_family ||
      query.level ||
      query.employment_type ||
      query.sort !== 'recent',
  );
}

export function buildJobsPath(
  query: JobQuery,
  overrides: Partial<Pick<JobQuery, 'page'>> = {},
): string {
  const params = new URLSearchParams();
  if (query.q) params.set('q', query.q);
  if (query.location) params.set('location', query.location);
  if (query.work) params.set('work', query.work);
  if (query.role_family) params.set('role_family', query.role_family);
  if (query.level) params.set('level', query.level);
  if (query.employment_type) params.set('employment_type', query.employment_type);
  if (query.sort !== 'recent') params.set('sort', query.sort);
  const page = overrides.page ?? query.page;
  if (page > 1) params.set('page', String(page));
  const search = params.toString();
  return search ? `/jobs?${search}` : '/jobs';
}

export function buildJobsCanonicalUrl(query: JobQuery, page: number, origin: string): string {
  const path = buildJobsPath(query, { page });
  return `${origin.replace(/\/+$/, '')}${path}`;
}

function jobSearchHaystack(job: PublicJob): string {
  return [
    job.title,
    job.company,
    job.location,
    job.summary,
    job.source,
    sourceLabel(job.source),
    ...job.skill_tags,
    roleFamilyLabel(job.role_family),
    job.level ? LEVEL_LABELS[job.level] : '',
    WORK_LABELS[job.work_arrangement],
    EMPLOYMENT_LABELS[job.employment_type],
  ]
    .join(' ')
    .toLowerCase();
}

function compareRecent(a: PublicJob, b: PublicJob): number {
  return (
    Date.parse(b.posted_at) - Date.parse(a.posted_at) ||
    Date.parse(b.last_verified_at) - Date.parse(a.last_verified_at) ||
    b.job_key - a.job_key
  );
}

function compareVerified(a: PublicJob, b: PublicJob): number {
  return Date.parse(b.last_verified_at) - Date.parse(a.last_verified_at) || compareRecent(a, b);
}

function salaryRank(job: PublicJob): number {
  if (job.salary_max !== null) return job.salary_max;
  if (job.salary_min !== null) return job.salary_min;
  return Number.NEGATIVE_INFINITY;
}

export function filterAndSortJobs(jobs: PublicJob[], query: JobQuery): PublicJob[] {
  const terms = query.q
    .toLowerCase()
    .split(/\s+/)
    .map((term) => term.trim())
    .filter(Boolean);
  const location = query.location.toLowerCase();

  const filtered = jobs.filter((job) => {
    if (!job.verified) return false;
    if (query.work && job.work_arrangement !== query.work) return false;
    if (query.role_family && job.role_family !== query.role_family) return false;
    if (query.level && job.level !== query.level) return false;
    if (query.employment_type && job.employment_type !== query.employment_type) return false;
    if (location && !job.location.toLowerCase().includes(location)) return false;
    if (terms.length > 0) {
      const haystack = jobSearchHaystack(job);
      if (terms.some((term) => !haystack.includes(term))) return false;
    }
    return true;
  });

  return filtered.sort((a, b) => {
    if (query.sort === 'verified') return compareVerified(a, b);
    if (query.sort === 'salary_desc') {
      const diff = salaryRank(b) - salaryRank(a);
      if (Number.isFinite(diff) && diff !== 0) return diff;
      return compareRecent(a, b);
    }
    return compareRecent(a, b);
  });
}

export function paginateJobs(
  jobs: PublicJob[],
  query: JobQuery,
  pageSize = PAGE_SIZE,
): PaginatedJobs {
  const totalItems = jobs.length;
  const totalPages = Math.max(1, Math.ceil(totalItems / pageSize));
  const page = Math.min(Math.max(1, query.page), totalPages);
  const start = (page - 1) * pageSize;
  const pageJobs = jobs.slice(start, start + pageSize);
  return {
    jobs: pageJobs,
    page,
    totalPages,
    totalItems,
    startIndex: totalItems === 0 ? 0 : start + 1,
    endIndex: totalItems === 0 ? 0 : start + pageJobs.length,
  };
}

export function similarJobs(
  target: PublicJob | null,
  allJobs: PublicJob[],
  limit = 3,
): PublicJob[] {
  const candidates = allJobs.filter(
    (job) => job.verified && (!target || job.slug !== target.slug),
  );
  if (candidates.length === 0) return [];

  if (!target) {
    return [...candidates].sort(compareRecent).slice(0, limit);
  }

  const targetSkills = new Set(target.skill_tags.map((tag) => tag.toLowerCase()));
  const scored = candidates.map((job) => {
    let score = 0;
    if (job.role_family && job.role_family === target.role_family) score += 4;
    if (job.level && job.level === target.level) score += 1;
    if (job.work_arrangement === target.work_arrangement) score += 1;
    if (job.location.toLowerCase() === target.location.toLowerCase()) score += 1;
    for (const skill of job.skill_tags) {
      if (targetSkills.has(skill.toLowerCase())) score += 2;
    }
    return { job, score };
  });

  scored.sort((a, b) => b.score - a.score || compareRecent(a.job, b.job));
  return scored.slice(0, limit).map((item) => item.job);
}

export function paginationItems(page: number, totalPages: number): Array<number | 'ellipsis'> {
  if (totalPages <= 7) {
    return Array.from({ length: totalPages }, (_, index) => index + 1);
  }
  const items: Array<number | 'ellipsis'> = [1];
  const start = Math.max(2, page - 1);
  const end = Math.min(totalPages - 1, page + 1);
  if (start > 2) items.push('ellipsis');
  for (let n = start; n <= end; n += 1) items.push(n);
  if (end < totalPages - 1) items.push('ellipsis');
  items.push(totalPages);
  return items;
}
