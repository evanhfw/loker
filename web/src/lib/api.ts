import { injectTraceHeaders } from '../server/telemetry';
import {
  isSafeSlug,
  parseJobTombstone,
  parsePublicJob,
  parsePublicJobsResponse,
  type JobTombstone,
  type PublicJob,
} from './jobs';

export const DEFAULT_API_ORIGIN = 'http://127.0.0.1:8080';

type Env = Record<string, string | undefined>;

function httpOrigin(value: string | undefined, fallback: string): string {
  const candidate = (value || '').trim().replace(/\/+$/, '');
  if (!candidate) return fallback;
  try {
    const url = new URL(candidate);
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return fallback;
    return candidate;
  } catch {
    return fallback;
  }
}

export function getApiOrigin(env: Env = process.env): string {
  return httpOrigin(env.PUBLIC_API_ORIGIN || env.GO_API_URL, DEFAULT_API_ORIGIN);
}

export function getSiteOrigin(url: URL, env: Env = process.env): string {
  const configured = httpOrigin(env.PUBLIC_WEB_ORIGIN, '');
  return configured || url.origin;
}

export function getAppOrigin(env: Env = process.env): string | null {
  const value = httpOrigin(env.PUBLIC_APP_ORIGIN, '');
  return value || null;
}

export class JobsApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = 'JobsApiError';
    this.status = status;
  }
}

export interface FetchJobsOptions {
  origin?: string;
  limit?: number;
  offset?: number;
  fetchImpl?: typeof fetch;
  signal?: AbortSignal;
  env?: Env;
  now?: Date;
}

function requestHeaders(): Record<string, string> {
  return injectTraceHeaders({ accept: 'application/json' });
}

export async function fetchPublicJobs(options: FetchJobsOptions = {}): Promise<PublicJob[]> {
  const origin = httpOrigin(options.origin, getApiOrigin(options.env));
  const limit = Math.min(Math.max(options.limit ?? 100, 1), 100);
  const offset = Math.max(options.offset ?? 0, 0);
  const fetchImpl = options.fetchImpl ?? fetch;
  const signal = options.signal ?? AbortSignal.timeout(4000);
  const query = offset > 0 ? `?limit=${limit}&offset=${offset}` : `?limit=${limit}`;
  let response: Response;
  try {
    response = await fetchImpl(`${origin}/v1/jobs${query}`, {
      headers: requestHeaders(),
      signal,
    });
  } catch (error) {
    throw new JobsApiError(
      error instanceof Error ? `jobs API request failed: ${error.name}` : 'jobs API request failed',
      503,
    );
  }
  if (!response.ok) {
    throw new JobsApiError(`jobs API returned ${response.status}`, response.status);
  }
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    throw new JobsApiError('jobs API returned invalid JSON', 502);
  }
  return parsePublicJobsResponse(body, options.now);
}

/**
 * Fetch the full public board by following the API's offset pagination.
 * The board renders filters and pagination client-side, so partial data would
 * silently hide older verified jobs.
 */
export async function fetchAllPublicJobs(options: FetchJobsOptions = {}): Promise<PublicJob[]> {
  const pageLimit = 100;
  const all: PublicJob[] = [];
  const maxPages = 200;
  for (let pageIndex = 0; pageIndex < maxPages; pageIndex += 1) {
    const page = await fetchPublicJobs({ ...options, limit: pageLimit, offset: all.length });
    all.push(...page);
    if (page.length < pageLimit) break;
  }
  return all;
}

export type PublicJobDetail =
  | { kind: 'active'; job: PublicJob }
  | { kind: 'closed'; tombstone: JobTombstone }
  | { kind: 'missing' };

export async function fetchPublicJobDetail(
  slug: string,
  options: FetchJobsOptions = {},
): Promise<PublicJobDetail> {
  if (!isSafeSlug(slug)) return { kind: 'missing' };
  const origin = httpOrigin(options.origin, getApiOrigin(options.env));
  const fetchImpl = options.fetchImpl ?? fetch;
  const signal = options.signal ?? AbortSignal.timeout(4000);
  let response: Response;
  try {
    response = await fetchImpl(`${origin}/v1/jobs/${encodeURIComponent(slug)}`, {
      headers: requestHeaders(),
      signal,
    });
  } catch (error) {
    throw new JobsApiError(
      error instanceof Error ? `job API request failed: ${error.name}` : 'job API request failed',
      503,
    );
  }
  if (response.status === 404) return { kind: 'missing' };
  if (response.status === 410) {
    try {
      const tombstone = parseJobTombstone(await response.json());
      return tombstone ? { kind: 'closed', tombstone } : { kind: 'missing' };
    } catch {
      return { kind: 'missing' };
    }
  }
  if (!response.ok) {
    throw new JobsApiError(`job API returned ${response.status}`, response.status);
  }
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    throw new JobsApiError('job API returned invalid JSON', 502);
  }
  const job = parsePublicJob(body, options.now);
  return job ? { kind: 'active', job } : { kind: 'missing' };
}

export async function fetchPublicJob(
  slug: string,
  options: FetchJobsOptions = {},
): Promise<PublicJob | null> {
  const detail = await fetchPublicJobDetail(slug, options);
  return detail.kind === 'active' ? detail.job : null;
}

export interface ReportJobResult {
  ok: boolean;
  status: number;
  error?: string;
}

export interface ReportJobOptions {
  origin?: string;
  cookie?: string | null;
  authorization?: string | null;
  fetchImpl?: typeof fetch;
  env?: Env;
  signal?: AbortSignal;
}

function reportErrorMessage(status: number): string {
  if (status === 401) return 'Sign in to report this job.';
  if (status === 403) return 'You do not have permission to report this job.';
  if (status === 404) return 'This job could not be reported.';
  if (status === 429) return 'Too many reports. Try again later.';
  return 'Could not send report. Try again.';
}

/**
 * Forward the public "Report closed" action to the Go API. The API contract for
 * reports is POST /v1/jobs/{slug}/report with `{ "reason": "closed" }`; session
 * cookies are forwarded when the API requires authentication.
 */
export async function reportClosedJob(
  slug: string,
  options: ReportJobOptions = {},
): Promise<ReportJobResult> {
  if (!isSafeSlug(slug)) {
    return { ok: false, status: 400, error: 'Invalid job slug.' };
  }
  const origin = httpOrigin(options.origin, getApiOrigin(options.env));
  const fetchImpl = options.fetchImpl ?? fetch;
  const headers = injectTraceHeaders({
    accept: 'application/json',
    'content-type': 'application/json',
  });
  if (options.cookie) headers.cookie = options.cookie;
  if (options.authorization) headers.authorization = options.authorization;

  let response: Response;
  try {
    response = await fetchImpl(`${origin}/v1/jobs/${encodeURIComponent(slug)}/report`, {
      method: 'POST',
      headers,
      body: JSON.stringify({ reason: 'closed' }),
      signal: options.signal ?? AbortSignal.timeout(5000),
    });
  } catch {
    return { ok: false, status: 502, error: 'Reporting service unavailable.' };
  }

  if (response.ok) {
    return { ok: true, status: response.status };
  }
  if (response.status === 404 || response.status === 405) {
    return { ok: false, status: 502, error: 'Reporting is not available right now.' };
  }
  return {
    ok: false,
    status: response.status >= 400 && response.status < 600 ? response.status : 502,
    error: reportErrorMessage(response.status),
  };
}


export interface SaveJobResult {
  ok: boolean;
  status: number;
  error?: string;
  saved?: Record<string, unknown>;
}

export interface SaveJobOptions {
  origin?: string;
  cookie?: string | null;
  fetchImpl?: typeof fetch;
  env?: Env;
  signal?: AbortSignal;
  now?: Date;
}

function cookieValue(cookieHeader: string | null | undefined, name: string): string {
  if (!cookieHeader) return '';
  for (const part of cookieHeader.split(';')) {
    const index = part.indexOf('=');
    if (index <= 0) continue;
    if (part.slice(0, index).trim() === name) return part.slice(index + 1).trim();
  }
  return '';
}

export function savedJobSnapshot(job: PublicJob): Record<string, unknown> {
  return {
    job_key: job.job_key,
    slug: job.slug,
    title: job.title,
    company: job.company,
    company_domain: job.company_domain,
    company_verified: job.company_verified,
    company_logo_url: job.company_logo_url,
    location: job.location,
    work_arrangement: job.work_arrangement,
    employment_type: job.employment_type,
    salary_display: job.salary_display,
    role_family: job.role_family,
    level: job.level,
    summary: job.summary,
    skill_tags: job.skill_tags,
    apply_url: job.apply_url,
    source: job.source,
    verified: job.verified,
    last_verified_at: job.last_verified_at,
    posted_at: job.posted_at,
  };
}

/**
 * Save a public job to the signed-in user's tracker through the Go API.
 * Public job details are fetched first so the stored snapshot is safe metadata only.
 */
export async function saveJob(
  slug: string,
  options: SaveJobOptions = {},
): Promise<SaveJobResult> {
  if (!isSafeSlug(slug)) {
    return { ok: false, status: 400, error: 'Invalid job slug.' };
  }
  const origin = httpOrigin(options.origin, getApiOrigin(options.env));
  const fetchImpl = options.fetchImpl ?? fetch;
  const signal = options.signal ?? AbortSignal.timeout(5000);
  const detail = await fetchPublicJobDetail(slug, {
    origin,
    fetchImpl,
    env: options.env,
    signal,
    now: options.now,
  });
  if (detail.kind === 'missing') {
    return { ok: false, status: 404, error: 'This job is no longer available.' };
  }
  if (detail.kind === 'closed') {
    return { ok: false, status: 410, error: 'This job listing is closed.' };
  }
  const headers = injectTraceHeaders({
    accept: 'application/json',
    'content-type': 'application/json',
  });
  if (options.cookie) headers.cookie = options.cookie;
  const csrf = cookieValue(options.cookie, 'loker_csrf');
  if (csrf) headers['x-csrf-token'] = csrf;
  let response: Response;
  try {
    response = await fetchImpl(`${origin}/v1/me/saved-jobs`, {
      method: 'POST',
      headers,
      body: JSON.stringify({
        job_key: detail.job.job_key,
        job_snapshot: savedJobSnapshot(detail.job),
      }),
      signal,
    });
  } catch {
    return { ok: false, status: 503, error: 'Service unavailable. Try again.' };
  }
  if (response.ok) {
    let saved: Record<string, unknown> | undefined;
    try {
      const body: unknown = await response.json();
      if (body && typeof body === 'object') saved = body as Record<string, unknown>;
    } catch {
      saved = undefined;
    }
    return { ok: true, status: response.status, saved };
  }
  if (response.status === 401 || response.status === 403) {
    return { ok: false, status: response.status, error: 'Sign in to save this job.' };
  }
  if (response.status === 404 || response.status === 410) {
    return { ok: false, status: response.status, error: 'This job is no longer available.' };
  }
  if (response.status === 400) {
    let message = 'Could not save this job. Try again.';
    try {
      const body = (await response.json()) as { error?: unknown };
      if (typeof body.error === 'string' && body.error) message = body.error;
    } catch {
      // keep generic message
    }
    return { ok: false, status: response.status, error: message };
  }
  return { ok: false, status: response.status, error: 'Could not save this job. Try again.' };
}
