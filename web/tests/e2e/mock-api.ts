import { buildSampleJobs, type RawSampleJob } from '../fixtures/jobs';

const jobs = buildSampleJobs();
const reports: Array<{ slug: string; body: unknown; cookie: string | null }> = [];
const saved: Array<{ body: unknown; cookie: string | null }> = [];

function activeJob(job: RawSampleJob): boolean {
  if (job.verified !== true) return false;
  if (job.status === 'closed') return false;
  if (typeof job.expires_at === 'string') {
    const expires = Date.parse(job.expires_at);
    if (!Number.isNaN(expires) && expires <= Date.now()) return false;
  }
  return true;
}

function json(value: unknown, status = 200): Response {
  return new Response(JSON.stringify(value), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

const server = Bun.serve({
  hostname: '127.0.0.1',
  port: 4010,
  async fetch(request) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (path === '/healthz') return json({ status: 'ok', service: 'mock-gold-api' });
    if (path === '/__reports') {
      if (request.method === 'DELETE') {
        reports.length = 0;
        return json({ ok: true });
      }
      return json({ reports });
    }
    if (path === '/__saved') {
      if (request.method === 'DELETE') {
        saved.length = 0;
        return json({ ok: true });
      }
      return json({ saved });
    }

    if (request.method === 'GET' && path === '/v1/jobs') {
      const limitRaw = Number.parseInt(url.searchParams.get('limit') ?? '20', 10);
      const limit = Number.isFinite(limitRaw) ? Math.min(Math.max(limitRaw, 1), 100) : 20;
      const sliced = jobs.slice(0, limit);
      return json({ jobs: sliced, count: sliced.length });
    }

    const detailMatch = path.match(/^\/v1\/jobs\/([^/]+)$/);
    if (request.method === 'GET' && detailMatch) {
      const slug = decodeURIComponent(detailMatch[1]);
      const job = jobs.find((candidate) => candidate.slug === slug && activeJob(candidate));
      if (!job) return json({ error: 'job not found' }, 404);
      return json(job);
    }

    if (request.method === 'POST' && path === '/v1/me/saved-jobs') {
      const body = await request.json().catch(() => null);
      if (!body || typeof body !== 'object' || !('job_key' in body)) {
        return json({ error: 'job_key is required' }, 400);
      }
      saved.push({ body, cookie: request.headers.get('cookie') });
      return json(body, 201);
    }

    const reportMatch = path.match(/^\/v1\/jobs\/([^/]+)\/report$/);
    if (request.method === 'POST' && reportMatch) {
      const slug = decodeURIComponent(reportMatch[1]);
      const body = await request.json().catch(() => null);
      if (!body || typeof body !== 'object') return json({ error: 'invalid report' }, 400);
      reports.push({ slug, body, cookie: request.headers.get('cookie') });
      return json({ status: 'accepted' }, 202);
    }

    return json({ error: 'not found' }, 404);
  },
});

console.log(`mock-gold-api listening on http://127.0.0.1:${server.port}`);
