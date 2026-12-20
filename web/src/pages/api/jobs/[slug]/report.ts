import type { APIRoute } from 'astro';
import { isSafeSlug } from '../../../../lib/jobs';
import { getSiteOrigin, reportClosedJob } from '../../../../lib/api';

export const prerender = false;

export const POST: APIRoute = async ({ params, request }) => {
  const slug = params.slug ?? '';
  const wantsJson =
    request.headers.get('accept')?.includes('application/json') ||
    request.headers.get('content-type')?.includes('application/json') ||
    request.headers.get('x-requested-with') === 'fetch';

  if (!isSafeSlug(slug)) {
    return new Response(JSON.stringify({ ok: false, error: 'Invalid job slug.' }), {
      status: 400,
      headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
    });
  }

  const result = await reportClosedJob(slug, {
    cookie: request.headers.get('cookie'),
    authorization: request.headers.get('authorization'),
  });

  if (wantsJson) {
    const body = result.ok ? { ok: true } : { ok: false, error: result.error };
    return new Response(JSON.stringify(body), {
      status: result.ok ? 202 : result.status,
      headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
    });
  }

  const fallback = new URL(
    `/jobs/${encodeURIComponent(slug)}?${result.ok ? 'reported=1' : 'report_error=1'}`,
    getSiteOrigin(new URL(request.url)),
  );
  return Response.redirect(fallback, 303);
};
