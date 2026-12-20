import { describe, expect, test } from 'bun:test';
import {
  fetchPublicJob,
  fetchPublicJobDetail,
  fetchPublicJobs,
  getApiOrigin,
  getAppOrigin,
  getSiteOrigin,
  JobsApiError,
  reportClosedJob,
  saveJob,
} from '../src/lib/api';
import { RAW_JD_SENTINEL, buildSampleJobs, makeRawJob } from './fixtures/jobs';

const NOW = new Date('2026-12-19T12:00:00Z');

function fakeFetch(handler: (url: string, init?: RequestInit) => Response | Promise<Response>) {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const fn = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
    calls.push({ url, init });
    return handler(url, init);
  }) as typeof fetch;
  return { fn, calls };
}

describe('origin helpers', () => {
  test('prefers PUBLIC_API_ORIGIN, falls back to GO_API_URL and default', () => {
    expect(getApiOrigin({ PUBLIC_API_ORIGIN: 'https://api.example.test/', GO_API_URL: 'http://x' })).toBe(
      'https://api.example.test',
    );
    expect(getApiOrigin({ GO_API_URL: 'http://127.0.0.1:9999/' })).toBe('http://127.0.0.1:9999');
    expect(getApiOrigin({ PUBLIC_API_ORIGIN: 'javascript:alert(1)' })).toBe('http://127.0.0.1:8080');
    expect(getApiOrigin({})).toBe('http://127.0.0.1:8080');
  });

  test('resolves site/app origins from env with request origin fallback', () => {
    const reqUrl = new URL('https://staging.loker.example.test/jobs');
    expect(getSiteOrigin(reqUrl, { PUBLIC_WEB_ORIGIN: 'https://loker.example.test/' })).toBe(
      'https://loker.example.test',
    );
    expect(getSiteOrigin(reqUrl, {})).toBe('https://staging.loker.example.test');
    expect(getAppOrigin({ PUBLIC_APP_ORIGIN: 'https://app.loker.example.test/' })).toBe(
      'https://app.loker.example.test',
    );
    expect(getAppOrigin({ PUBLIC_APP_ORIGIN: 'not a url' })).toBeNull();
  });
});

describe('fetchPublicJobs', () => {
  test('requests the jobs contract, parses safe rows, and drops extra fields', async () => {
    const rawJobs = buildSampleJobs();
    const { fn, calls } = fakeFetch(() =>
      Response.json({ jobs: rawJobs, count: rawJobs.length }),
    );
    const jobs = await fetchPublicJobs({
      origin: 'https://api.example.test/',
      limit: 5,
      fetchImpl: fn,
      now: NOW,
    });
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe('https://api.example.test/v1/jobs?limit=5');
    expect(calls[0].init?.headers).toMatchObject({ accept: 'application/json' });
    expect(jobs).toHaveLength(16);
    expect(JSON.stringify(jobs)).not.toContain(RAW_JD_SENTINEL);
    expect(jobs.every((job) => job.verified)).toBe(true);
  });

  test('clamps limit and raises typed errors for upstream failures', async () => {
    const { fn, calls } = fakeFetch(() => Response.json({ jobs: [] }));
    await fetchPublicJobs({ origin: 'https://api.example.test', limit: 500, fetchImpl: fn });
    expect(calls[0].url).toBe('https://api.example.test/v1/jobs?limit=100');

    const unavailable = fakeFetch(() => new Response('down', { status: 503 }));
    await expect(
      fetchPublicJobs({ origin: 'https://api.example.test', fetchImpl: unavailable.fn }),
    ).rejects.toBeInstanceOf(JobsApiError);

    const invalidJson = fakeFetch(() => new Response('not-json', { status: 200 }));
    await expect(
      fetchPublicJobs({ origin: 'https://api.example.test', fetchImpl: invalidJson.fn }),
    ).rejects.toMatchObject({ status: 502 });

    const network = fakeFetch(() => {
      throw new TypeError('network down');
    });
    await expect(
      fetchPublicJobs({ origin: 'https://api.example.test', fetchImpl: network.fn }),
    ).rejects.toMatchObject({ status: 503 });
  });
});

describe('fetchPublicJob', () => {
  test('returns null for 404 and unsafe slugs without calling the API', async () => {
    const missing = fakeFetch(() => Response.json({ error: 'job not found' }, { status: 404 }));
    expect(
      await fetchPublicJob('missing-404', { origin: 'https://api.example.test', fetchImpl: missing.fn }),
    ).toBeNull();
    expect(missing.calls).toHaveLength(1);
    expect(missing.calls[0].url).toBe('https://api.example.test/v1/jobs/missing-404');

    const unsafe = fakeFetch(() => Response.json(makeRawJob()));
    expect(
      await fetchPublicJob('../secret', { origin: 'https://api.example.test', fetchImpl: unsafe.fn }),
    ).toBeNull();
    expect(unsafe.calls).toHaveLength(0);
  });

  test('parses the detail response and throws on upstream errors', async () => {
    const detail = fakeFetch(() => Response.json(makeRawJob()));
    const job = await fetchPublicJob('data-analyst-flip-1', {
      origin: 'https://api.example.test',
      fetchImpl: detail.fn,
      now: NOW,
    });
    expect(job?.slug).toBe('data-analyst-flip-1');

    const broken = fakeFetch(() => new Response('oops', { status: 500 }));
    await expect(
      fetchPublicJob('data-analyst-flip-1', {
        origin: 'https://api.example.test',
        fetchImpl: broken.fn,
      }),
    ).rejects.toMatchObject({ status: 500 });

    const gone = fakeFetch(() =>
      Response.json(
        {
          job_key: 9,
          slug: 'closed-role-9',
          status: 'closed',
          status_reason: 'soft_404',
          title: 'Closed Role',
          company: 'Example',
          location: 'Jakarta',
          last_checked_at: '2026-12-18T10:00:00Z',
          apply_disabled: true,
        },
        { status: 410 },
      ),
    );
    const closed = await fetchPublicJobDetail('closed-role-9', {
      origin: 'https://api.example.test',
      fetchImpl: gone.fn,
    });
    expect(closed.kind).toBe('closed');
    if (closed.kind === 'closed') {
      expect(closed.tombstone.status).toBe('closed');
      expect(closed.tombstone.status_reason).toBe('soft_404');
      expect(closed.tombstone.last_checked_at).toBe('2026-12-18T10:00:00.000Z');
      expect(closed.tombstone.apply_disabled).toBe(true);
    }
    const missing = fakeFetch(() => Response.json({ error: 'job not found' }, { status: 404 }));
    expect(
      await fetchPublicJobDetail('missing-404', {
        origin: 'https://api.example.test',
        fetchImpl: missing.fn,
      }),
    ).toEqual({ kind: 'missing' });
  });
});

describe('reportClosedJob', () => {
  test('posts the closed reason to the API and forwards auth headers', async () => {
    const { fn, calls } = fakeFetch(() => Response.json({ ok: true }, { status: 202 }));
    const result = await reportClosedJob('data-analyst-flip-1', {
      origin: 'https://api.example.test',
      cookie: 'session=abc',
      authorization: 'Bearer token',
      fetchImpl: fn,
    });
    expect(result).toEqual({ ok: true, status: 202 });
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe('https://api.example.test/v1/jobs/data-analyst-flip-1/report');
    expect(calls[0].init?.method).toBe('POST');
    expect(calls[0].init?.headers).toMatchObject({
      accept: 'application/json',
      'content-type': 'application/json',
      cookie: 'session=abc',
      authorization: 'Bearer token',
    });
    expect(JSON.parse(String(calls[0].init?.body))).toEqual({ reason: 'closed' });
  });

  test('maps auth, rate-limit, missing endpoint, and network failures safely', async () => {
    const make = (status: number) =>
      fakeFetch(() => Response.json({ error: 'upstream' }, { status })).fn;

    expect(
      await reportClosedJob('data-analyst-flip-1', {
        origin: 'https://api.example.test',
        fetchImpl: make(401),
      }),
    ).toEqual({ ok: false, status: 401, error: 'Sign in to report this job.' });

    expect(
      await reportClosedJob('data-analyst-flip-1', {
        origin: 'https://api.example.test',
        fetchImpl: make(429),
      }),
    ).toEqual({ ok: false, status: 429, error: 'Too many reports. Try again later.' });

    expect(
      await reportClosedJob('data-analyst-flip-1', {
        origin: 'https://api.example.test',
        fetchImpl: make(404),
      }),
    ).toEqual({ ok: false, status: 502, error: 'Reporting is not available right now.' });

    const network = fakeFetch(() => {
      throw new TypeError('offline');
    });
    expect(
      await reportClosedJob('data-analyst-flip-1', {
        origin: 'https://api.example.test',
        fetchImpl: network.fn,
      }),
    ).toEqual({ ok: false, status: 502, error: 'Reporting service unavailable.' });

    const badSlug = fakeFetch(() => Response.json({}));
    expect(
      await reportClosedJob('../bad', {
        origin: 'https://api.example.test',
        fetchImpl: badSlug.fn,
      }),
    ).toEqual({ ok: false, status: 400, error: 'Invalid job slug.' });
    expect(badSlug.calls).toHaveLength(0);
  });
});


describe('saveJob', () => {
  test('fetches safe job detail and posts key + snapshot with cookie and csrf', async () => {
    const rawJob = makeRawJob();
    const { fn, calls } = fakeFetch((url) => {
      if (url.endsWith('/v1/jobs/data-analyst-flip-1')) return Response.json(rawJob);
      if (url.endsWith('/v1/me/saved-jobs')) {
        return Response.json({ job_key: 1, job_snapshot: { title: 'Data Analyst' }, version: 1 }, { status: 201 });
      }
      return Response.json({ error: 'not found' }, { status: 404 });
    });
    const result = await saveJob('data-analyst-flip-1', {
      origin: 'https://api.example.test',
      cookie: 'loker_session=sess; loker_csrf=csrf-token',
      fetchImpl: fn,
      now: NOW,
    });
    expect(result.ok).toBe(true);
    expect(result.status).toBe(201);
    expect(calls).toHaveLength(2);
    expect(calls[0].url).toBe('https://api.example.test/v1/jobs/data-analyst-flip-1');
    expect(calls[1].url).toBe('https://api.example.test/v1/me/saved-jobs');
    const headers = new Headers(calls[1].init?.headers);
    expect(headers.get('cookie')).toContain('loker_session=sess');
    expect(headers.get('x-csrf-token')).toBe('csrf-token');
    const sent = JSON.parse(String(calls[1].init?.body)) as {
      job_key: number;
      job_snapshot: Record<string, unknown>;
    };
    expect(sent.job_key).toBe(1);
    expect(sent.job_snapshot.title).toBe('Data Analyst');
    expect(sent.job_snapshot.company).toBe('Flip');
    expect(JSON.stringify(sent.job_snapshot)).not.toContain(RAW_JD_SENTINEL);
  });

  test('maps auth, missing, closed, and network failures to user-safe errors', async () => {
    const auth = fakeFetch((url) => {
      if (url.includes('/v1/jobs/')) return Response.json(makeRawJob());
      return Response.json({ error: 'csrf check failed' }, { status: 403 });
    });
    expect(
      await saveJob('data-analyst-flip-1', {
        origin: 'https://api.example.test',
        fetchImpl: auth.fn,
        now: NOW,
      }),
    ).toEqual({ ok: false, status: 403, error: 'Sign in to save this job.' });

    const missing = fakeFetch(() => Response.json({ error: 'job not found' }, { status: 404 }));
    expect(
      await saveJob('data-analyst-flip-1', {
        origin: 'https://api.example.test',
        fetchImpl: missing.fn,
        now: NOW,
      }),
    ).toEqual({ ok: false, status: 404, error: 'This job is no longer available.' });

    const closed = fakeFetch((url) => {
      if (url.includes('/v1/jobs/')) {
        return Response.json(
          {
            job_key: 9,
            slug: 'closed-role-9',
            status: 'closed',
            status_reason: 'soft_404',
            title: 'Closed Role',
            company: 'Example',
            location: 'Jakarta',
            last_checked_at: '2026-12-18T10:00:00Z',
            apply_disabled: true,
          },
          { status: 410 },
        );
      }
      return Response.json({ error: 'unexpected' }, { status: 500 });
    });
    const closedResult = await saveJob('closed-role-9', {
      origin: 'https://api.example.test',
      fetchImpl: closed.fn,
      now: NOW,
    });
    expect(closedResult).toEqual({
      ok: false,
      status: 410,
      error: 'This job listing is closed.',
    });
  });
});
