import type { APIRoute } from 'astro';
import { getAppOrigin, saveJob } from '../../../../lib/api';
import { isSafeSlug } from '../../../../lib/jobs';

export const prerender = false;

function safeNext(raw: string | null, fallback: string): string {
  const value = (raw ?? '').trim();
  if (!value.startsWith('/') || value.startsWith('//') || value.includes('\\')) return fallback;
  return value;
}

function redirectWith(url: string, key: string, value: string): Response {
  const target = new URL(url, 'http://localhost');
  target.searchParams.set(key, value);
  return new Response(null, {
    status: 303,
    headers: {
      Location: `${target.pathname}${target.search}`,
      'cache-control': 'no-store',
    },
  });
}

export const POST: APIRoute = async ({ params, request }) => {
  const slug = params.slug ?? '';
  const fallback = `/jobs/${encodeURIComponent(slug)}`;
  const acceptsJson =
    request.headers.get('accept')?.includes('application/json') ||
    request.headers.get('x-requested-with') === 'fetch';
  if (!isSafeSlug(slug)) {
    if (acceptsJson) {
      return new Response(JSON.stringify({ ok: false, error: 'Invalid job slug.' }), {
        status: 400,
        headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
      });
    }
    return Response.redirect(new URL('/jobs', request.url), 303);
  }

  let next = fallback;
  const contentType = request.headers.get('content-type') ?? '';
  if (contentType.includes('application/json')) {
    const body = await request.json().catch(() => null);
    if (body && typeof body === 'object' && 'next' in body && typeof body.next === 'string') {
      next = safeNext(body.next, fallback);
    }
  } else if (contentType.includes('form')) {
    const form = await request.formData().catch(() => null);
    const rawNext = form?.get('next');
    next = safeNext(typeof rawNext === 'string' ? rawNext : null, fallback);
  }

  const result = await saveJob(slug, {
    cookie: request.headers.get('cookie'),
    env: process.env,
  });
  if (acceptsJson) {
    return new Response(JSON.stringify({ ok: result.ok, error: result.error }), {
      status: result.ok ? 200 : result.status,
      headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
    });
  }
  if (result.ok) {
    return redirectWith(next, 'saved', '1');
  }
  if (result.status === 401 || result.status === 403) {
    const appOrigin = getAppOrigin();
    if (appOrigin) {
      const login = new URL('/login', `${appOrigin}/`);
      login.searchParams.set('next', next);
      return Response.redirect(login.toString(), 303);
    }
    return redirectWith(next, 'save_error', 'signin');
  }
  return redirectWith(next, 'save_error', result.status === 410 ? 'closed' : '1');
};
