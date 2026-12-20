import seedJson from '../fixtures/seed_profile.json';
import { buildSampleJobs } from '../../web/tests/fixtures/jobs';

type JsonObject = Record<string, any>;

interface MockPick extends JsonObject {
  id: string;
  job_key: number;
  status: string;
  dismissed_reason: string | null;
  viewed_at: string | null;
  updated_at: string;
  job_snapshot: JsonObject;
}

interface SeedFixture {
  user: JsonObject;
  profile: JsonObject;
  preferences: JsonObject;
  facts: JsonObject[];
  proposal: JsonObject;
  cv: JsonObject;
  daily_picks: { pick_date: string; items: MockPick[] };
  tailored_resume: JsonObject;
  application: JsonObject;
  application_event: JsonObject;
}

interface Modes {
  failJobs: boolean;
  emptyJobs: boolean;
  failPicks: boolean;
  emptyPicks: boolean;
  failMe: boolean;
  emptyApplications: boolean;
  emptySaved: boolean;
}

interface MockState {
  user: JsonObject;
  profile: JsonObject;
  preferences: JsonObject;
  facts: JsonObject[];
  cv: JsonObject | null;
  cvUploadedAt: number;
  proposals: JsonObject[];
  picks: MockPick[];
  savedJobs: JsonObject[];
  applications: JsonObject[];
  applicationEvents: JsonObject[];
  tailoredResumes: JsonObject[];
  modes: Modes;
  requests: string[];
  magicLinkEmails: string[];
  exportRequests: number;
  cvUploads: number;
}

const seed = seedJson as unknown as SeedFixture;
const jobs = buildSampleJobs();
const SESSION_COOKIE = 'loker_session=test-session';
const CSRF_VALUE = 'csrf-test.sig';
const MAGIC_VALUE = 'test-magic-token';

function freshState(): MockState {
  return {
    user: structuredClone(seed.user),
    profile: structuredClone(seed.profile),
    preferences: structuredClone(seed.preferences),
    facts: [],
    cv: null,
    cvUploadedAt: 0,
    proposals: [],
    picks: structuredClone(seed.daily_picks.items),
    savedJobs: [],
    applications: [structuredClone(seed.application)],
    applicationEvents: [structuredClone(seed.application_event)],
    tailoredResumes: [structuredClone(seed.tailored_resume)],
    modes: {
      failJobs: false,
      emptyJobs: false,
      failPicks: false,
      emptyPicks: false,
      failMe: false,
      emptyApplications: false,
      emptySaved: false,
    },
    requests: [],
    magicLinkEmails: [],
    exportRequests: 0,
    cvUploads: 0,
  };
}

let state = freshState();
const port = Number.parseInt(process.env.PORT ?? '4011', 10);

function json(value: unknown, status = 200, extraHeaders: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(value), {
    status,
    headers: { 'content-type': 'application/json', 'cache-control': 'no-store', ...extraHeaders },
  });
}

function hasSession(request: Request): boolean {
  return (request.headers.get('cookie') ?? '').includes(SESSION_COOKIE);
}

function page<T>(items: T[], limit = 100, offset = 0): Record<string, unknown> {
  const slice = items.slice(offset, offset + limit);
  return {
    items: slice,
    limit,
    offset,
    total: items.length,
    has_more: offset + slice.length < items.length,
  };
}

function feedFor(pickDate: string, items: MockPick[]) {
  const visible = items.filter((item) => item.status !== 'dismissed');
  const unreviewed = visible.filter((item) => item.status === 'new').length;
  return {
    pick_date: pickDate,
    timezone: 'Asia/Jakarta',
    items: visible,
    total: visible.length,
    unreviewed_count: unreviewed,
    reviewed: unreviewed === 0,
  };
}

function authRequired(): Response {
  return json({ error: 'unauthenticated' }, 401);
}

function toFact(proposal: JsonObject, overrides: Record<string, unknown>) {
  const merged = { ...proposal, ...overrides };
  const now = new Date().toISOString();
  return {
    id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa99',
    kind: merged.kind,
    organization: merged.organization ?? null,
    title: merged.title ?? null,
    location: merged.location ?? null,
    start_date: merged.start_date ?? null,
    end_date: merged.end_date ?? null,
    is_current: Boolean(merged.is_current),
    bullets: Array.isArray(merged.bullets) ? merged.bullets : [],
    skills: Array.isArray(merged.skills) ? merged.skills : [],
    source_cv_id: proposal.source_cv_id,
    source: 'cv',
    verified: true,
    verified_at: now,
    metadata: {},
    version: 1,
    created_at: now,
    updated_at: now,
  };
}

function maybeParseCv() {
  if (state.cv && (state.cv.status === 'uploaded' || state.cv.status === 'parsing')) {
    if (Date.now() - state.cvUploadedAt >= 150) {
      const now = new Date().toISOString();
      state.cv = { ...state.cv, status: 'parsed', parsed_at: now, updated_at: now };
      if (state.proposals.length === 0 && !state.facts.some((f) => f.title === seed.proposal.title)) {
        state.proposals = [
          {
            ...structuredClone(seed.proposal),
            status: 'pending',
            created_at: now,
            updated_at: now,
          },
        ];
      }
    }
  }
}

const server = Bun.serve({
  hostname: '127.0.0.1',
  port,
  async fetch(request) {
    const url = new URL(request.url);
    const path = url.pathname;
    const method = request.method;
    state.requests.push(`${method} ${path}`);

    if (path === '/healthz') return json({ status: 'ok', service: 'mock-qa-api' });
    if (path === '/__reset') {
      state = freshState();
      return json({ ok: true });
    }
    if (path === '/__mode' && method === 'POST') {
      const body = (await request.json().catch(() => ({}))) as Partial<Modes>;
      state.modes = { ...state.modes, ...body };
      return json({ ok: true, modes: state.modes });
    }
    if (path === '/__state') {
      return json({
        modes: state.modes,
        requests: state.requests,
        magic_link_emails: state.magicLinkEmails,
        export_requests: state.exportRequests,
        cv_uploads: state.cvUploads,
        cv_status: state.cv?.status ?? null,
        pending_proposals: state.proposals.map((p) => ({ id: p.id, status: p.status })),
        pick_statuses: state.picks.map((p) => ({
          id: p.id,
          status: p.status,
          dismissed_reason: p.dismissed_reason,
        })),
        fact_count: state.facts.length,
        onboarding_completed_at: state.profile.onboarding_completed_at,
        saved_jobs: state.savedJobs.length,
      });
    }

    // ---------------- Public jobs (web SSR) ----------------
    if (method === 'GET' && path === '/v1/jobs') {
      if (state.modes.failJobs) return json({ error: 'jobs unavailable' }, 503);
      if (state.modes.emptyJobs) return json({ jobs: [], count: 0, offset: 0 });
      return json({ jobs, count: jobs.length, offset: 0 });
    }
    const detailMatch = path.match(/^\/v1\/jobs\/([^/]+)$/);
    if (method === 'GET' && detailMatch) {
      if (state.modes.failJobs) return json({ error: 'jobs unavailable' }, 503);
      if (state.modes.emptyJobs) return json({ error: 'job not found' }, 404);
      const slug = decodeURIComponent(detailMatch[1]);
      const job = jobs.find((candidate) => candidate.slug === slug);
      if (!job) {
        if (slug === 'closed-role-900') {
          return json(
            {
              job_key: 900,
              slug,
              status: 'closed',
              status_reason: 'soft_404',
              title: 'Closed Role Should Be Hidden',
              company: 'Example',
              location: 'Jakarta',
              last_checked_at: '2026-12-18T10:00:00Z',
              apply_disabled: true,
            },
            410,
          );
        }
        return json({ error: 'job not found' }, 404);
      }
      return json(job);
    }
    const reportMatch = path.match(/^\/v1\/jobs\/([^/]+)\/report$/);
    if (method === 'POST' && reportMatch) {
      await request.json().catch(() => null);
      return json({ status: 'accepted' }, 202);
    }

    // ---------------- Auth ----------------
    if (method === 'GET' && path === '/v1/auth/csrf') {
      return json(
        { csrf_token: CSRF_VALUE },
        200,
        { 'set-cookie': `loker_csrf=${CSRF_VALUE}; Path=/; SameSite=Lax` },
      );
    }
    if (method === 'GET' && path === '/v1/auth/session') {
      if (!hasSession(request)) return authRequired();
      return json({ authenticated: true, user: state.user });
    }
    if (method === 'POST' && path === '/v1/auth/magic-link') {
      const body = (await request.json().catch(() => ({}))) as { email?: string };
      if (body.email) state.magicLinkEmails.push(body.email);
      return json({ message: 'If that email can sign in, a magic link has been sent.' }, 202);
    }
    if (method === 'POST' && path === '/v1/auth/magic-link/verify') {
      const body = (await request.json().catch(() => ({}))) as { token?: string };
      if (body.token !== MAGIC_VALUE) {
        return json({ error: 'invalid or expired token' }, 400);
      }
      state.profile = { ...state.profile, onboarding_completed_at: null };
      return json(
        { user: state.user },
        200,
        { 'set-cookie': 'loker_session=test-session; Path=/; HttpOnly; SameSite=Lax' },
      );
    }
    if (method === 'GET' && path === '/v1/auth/google/start') {
      return new Response(null, { status: 302, headers: { location: 'https://accounts.google.com/' } });
    }
    if (method === 'POST' && path === '/v1/auth/logout') {
      return json({ ok: true }, 200, { 'set-cookie': 'loker_session=; Path=/; Max-Age=0' });
    }
    if (method === 'POST' && path === '/v1/auth/account/delete') {
      return json({ status: 'pending_deletion' }, 202, {
        'set-cookie': 'loker_session=; Path=/; Max-Age=0',
      });
    }

    // ---------------- Authenticated workspace API ----------------
    if (path.startsWith('/v1/me/') || path === '/v1/me') {
      if (!hasSession(request)) return authRequired();
    }

    if (method === 'GET' && path === '/v1/me') {
      if (state.modes.failMe) return json({ error: 'profile unavailable' }, 503);
      return json({ user: state.user, profile: state.profile });
    }
    if (method === 'PATCH' && path === '/v1/me') {
      const body = (await request.json().catch(() => ({}))) as Partial<typeof seed.profile>;
      state.profile = { ...state.profile, ...body, version: state.profile.version + 1 };
      return json({ user: state.user, profile: state.profile });
    }
    if (method === 'GET' && path === '/v1/me/preferences') {
      return json(state.preferences);
    }
    if (method === 'PATCH' && path === '/v1/me/preferences') {
      const body = (await request.json().catch(() => ({}))) as Partial<typeof seed.preferences> & {
        version?: number;
      };
      const now = new Date().toISOString();
      state.preferences = {
        ...state.preferences,
        ...body,
        version: state.preferences.version + 1,
        updated_at: now,
      };
      return json(state.preferences);
    }
    if (method === 'GET' && path === '/v1/me/cvs') {
      maybeParseCv();
      return json(page(state.cv ? [state.cv] : []));
    }
    if (method === 'POST' && path === '/v1/me/cvs/upload') {
      const contentType = request.headers.get('content-type') ?? '';
      if (!contentType.includes('multipart/form-data')) {
        return json({ error: 'Upload a PDF or DOCX file.' }, 400);
      }
      let fileName = seed.cv.file_name;
      let size = seed.cv.size_bytes;
      try {
        const form = await request.formData();
        const file = form.get('file');
        if (file && typeof file === 'object' && 'name' in file) {
          fileName = String((file as File).name || fileName);
          size = Number((file as File).size || size);
        }
      } catch {
        return json({ error: 'Could not read the upload. Please try again.' }, 400);
      }
      state.cvUploads += 1;
      state.cv = {
        ...structuredClone(seed.cv),
        file_name: fileName,
        size_bytes: size,
        status: 'uploaded',
        uploaded_at: new Date().toISOString(),
        parsed_at: null,
        version: 1,
      };
      state.cvUploadedAt = Date.now();
      state.proposals = [];
      return json(state.cv, 201);
    }
    if (method === 'GET' && path === '/v1/me/fact-proposals') {
      maybeParseCv();
      const status = url.searchParams.get('status') ?? 'pending';
      const items = state.proposals.filter((p) => p.status === status);
      return json(page(items));
    }
    const proposalMatch = path.match(/^\/v1\/me\/fact-proposals\/([^/]+)\/(approve|reject)$/);
    if (method === 'POST' && proposalMatch) {
      const [, id, action] = proposalMatch;
      const index = state.proposals.findIndex((p) => p.id === id);
      if (index < 0) return json({ error: 'proposal not found' }, 404);
      const proposal = state.proposals[index];
      const now = new Date().toISOString();
      if (action === 'reject') {
        state.proposals = state.proposals.filter((p) => p.id !== id);
        return json({ proposal: { ...proposal, status: 'rejected', reviewed_at: now }, fact: null });
      }
      let edits: Record<string, unknown> = {};
      const text = await request.text().catch(() => '');
      if (text.trim()) {
        try {
          edits = JSON.parse(text) as Record<string, unknown>;
        } catch {
          return json({ error: 'Invalid request body.' }, 400);
        }
      }
      const fact = toFact(proposal, edits);
      state.facts = [fact, ...state.facts];
      state.proposals = state.proposals.filter((p) => p.id !== id);
      return json({
        proposal: { ...proposal, status: 'approved', reviewed_at: now, fact_bank_item_id: fact.id },
        fact,
      });
    }
    if (method === 'POST' && path === '/v1/me/onboarding/complete') {
      const now = new Date().toISOString();
      state.profile = {
        ...state.profile,
        onboarding_completed_at: state.profile.onboarding_completed_at ?? now,
        updated_at: now,
        version: state.profile.version + 1,
      };
      return json(state.profile);
    }

    if (method === 'GET' && path === '/v1/me/daily-picks') {
      if (state.modes.failPicks) return json({ error: 'Daily Picks are temporarily unavailable.' }, 503);
      if (state.modes.emptyPicks) {
        return json(feedFor(seed.daily_picks.pick_date, []));
      }
      return json(feedFor(seed.daily_picks.pick_date, state.picks));
    }
    if (method === 'GET' && path === '/v1/me/daily-picks/yesterday') {
      return json(feedFor('2026-12-19', []));
    }
    if (method === 'POST' && path === '/v1/me/daily-picks/review') {
      const now = new Date().toISOString();
      state.picks = state.picks.map((pick) =>
        pick.status === 'new' ? { ...pick, status: 'viewed', viewed_at: now, updated_at: now } : pick,
      );
      return json(feedFor(seed.daily_picks.pick_date, state.picks));
    }
    const pickMatch = path.match(/^\/v1\/me\/daily-picks\/([^/]+)\/(viewed|save|dismiss)$/);
    if (method === 'POST' && pickMatch) {
      const [, id, action] = pickMatch;
      const index = state.picks.findIndex((p) => p.id === id);
      if (index < 0) return json({ error: 'pick not found' }, 404);
      const now = new Date().toISOString();
      let pick = { ...state.picks[index] };
      if (action === 'viewed') {
        pick = { ...pick, status: pick.status === 'new' ? 'viewed' : pick.status, viewed_at: now, updated_at: now };
      } else if (action === 'save') {
        pick = { ...pick, status: 'saved', viewed_at: pick.viewed_at ?? now, updated_at: now };
        state.savedJobs = [
          {
            job_key: pick.job_key,
            job_snapshot: pick.job_snapshot,
            note: null,
            version: 1,
            saved_at: now,
            updated_at: now,
          },
          ...state.savedJobs.filter((job) => job.job_key !== pick.job_key),
        ];
      } else {
        const body = (await request.json().catch(() => ({}))) as { reason?: string };
        if (!body.reason) return json({ error: 'reason is required' }, 400);
        pick = {
          ...pick,
          status: 'dismissed',
          dismissed_reason: body.reason,
          dismissed_at: now,
          viewed_at: pick.viewed_at ?? now,
          updated_at: now,
        };
      }
      state.picks[index] = pick;
      return json(pick);
    }

    if (method === 'GET' && path === '/v1/me/saved-jobs') {
      if (state.modes.emptySaved) return json(page([]));
      return json(page(state.savedJobs));
    }
    if (method === 'POST' && path === '/v1/me/saved-jobs') {
      const body = (await request.json().catch(() => null)) as Record<string, unknown> | null;
      if (!body || typeof body !== 'object' || !('job_key' in body)) {
        return json({ error: 'job_key is required' }, 400);
      }
      const now = new Date().toISOString();
      const saved = {
        job_key: Number(body.job_key),
        job_snapshot: (body.job_snapshot as Record<string, unknown>) ?? {},
        note: null,
        version: 1,
        saved_at: now,
        updated_at: now,
      };
      state.savedJobs = [saved, ...state.savedJobs.filter((job) => job.job_key !== saved.job_key)];
      return json(saved, 201);
    }
    const savedMatch = path.match(/^\/v1\/me\/saved-jobs\/(\d+)$/);
    if (savedMatch && (method === 'PATCH' || method === 'DELETE')) {
      const key = Number(savedMatch[1]);
      if (method === 'DELETE') {
        state.savedJobs = state.savedJobs.filter((job) => job.job_key !== key);
        return new Response(null, { status: 204 });
      }
      const body = (await request.json().catch(() => ({}))) as Record<string, unknown>;
      state.savedJobs = state.savedJobs.map((job) =>
        job.job_key === key ? { ...job, ...body, updated_at: new Date().toISOString() } : job,
      );
      return json(state.savedJobs.find((job) => job.job_key === key));
    }

    if (method === 'GET' && path === '/v1/me/applications') {
      if (state.modes.emptyApplications) return json(page([]));
      return json(page(state.applications));
    }
    if (method === 'POST' && path === '/v1/me/applications') {
      const body = (await request.json().catch(() => ({}))) as Record<string, unknown>;
      const now = new Date().toISOString();
      const app = {
        id: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeee99',
        job_key: Number(body.job_key ?? 1),
        job_snapshot: (body.job_snapshot as Record<string, unknown>) ?? {},
        stage: 'saved',
        tailored_resume_id: null,
        cover_letter_id: null,
        note: null,
        applied_at: null,
        next_follow_up_at: null,
        version: 1,
        created_at: now,
        updated_at: now,
      };
      state.applications = [app, ...state.applications];
      return json(app, 201);
    }
    const eventMatch = path.match(/^\/v1\/me\/applications\/([^/]+)\/events$/);
    if (method === 'GET' && eventMatch) {
      const events = state.applicationEvents.filter(
        (event) => event.application_id === eventMatch[1],
      );
      return json(page(events));
    }
    const appMatch = path.match(/^\/v1\/me\/applications\/([^/]+)$/);
    if (appMatch && (method === 'GET' || method === 'PATCH' || method === 'DELETE')) {
      const index = state.applications.findIndex((app) => app.id === appMatch[1]);
      if (index < 0) return json({ error: 'application not found' }, 404);
      if (method === 'DELETE') {
        state.applications = state.applications.filter((app) => app.id !== appMatch[1]);
        return new Response(null, { status: 204 });
      }
      if (method === 'GET') return json(state.applications[index]);
      const body = (await request.json().catch(() => ({}))) as Record<string, unknown>;
      state.applications[index] = {
        ...state.applications[index],
        ...body,
        version: state.applications[index].version + 1,
        updated_at: new Date().toISOString(),
      };
      return json(state.applications[index]);
    }

    const resumeMatch = path.match(/^\/v1\/me\/tailored-resumes\/([^/]+)$/);
    if (method === 'GET' && resumeMatch) {
      const resume = state.tailoredResumes.find((item) => item.id === resumeMatch[1]);
      return resume ? json(resume) : json({ error: 'tailored resume not found' }, 404);
    }
    const coverMatch = path.match(/^\/v1\/me\/cover-letters\/([^/]+)$/);
    if (method === 'GET' && coverMatch) {
      return json({ error: 'cover letter not found' }, 404);
    }

    if (method === 'GET' && path === '/v1/me/export') {
      state.exportRequests += 1;
      return json({
        exported_at: new Date().toISOString(),
        user: state.user,
        profile: state.profile,
        preferences: state.preferences,
        facts: state.facts,
        cv_documents: state.cv ? [state.cv] : [],
        saved_jobs: state.savedJobs,
        applications: state.applications,
        application_events: state.applicationEvents,
        tailored_resumes: state.tailoredResumes,
        cover_letters: [],
      });
    }

    return json({ error: 'not found' }, 404);
  },
});

console.log(`mock-qa-api listening on http://127.0.0.1:${server.port}`);
