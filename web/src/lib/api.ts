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
  const fetchImpl = options.fetchImpl ?? fetch;
  const signal = options.signal ?? AbortSignal.timeout(4000);
  let response: Response;
  try {
    response = await fetchImpl(`${origin}/v1/jobs?limit=${limit}`, {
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
