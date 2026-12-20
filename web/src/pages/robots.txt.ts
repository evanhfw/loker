import type { APIRoute } from 'astro';
import { getSiteOrigin } from '../lib/api';
import { buildRobotsTxt } from '../lib/seo';

export const prerender = false;

export const GET: APIRoute = ({ url }) => {
  const origin = getSiteOrigin(url);
  return new Response(buildRobotsTxt(origin), {
    headers: {
      'content-type': 'text/plain; charset=utf-8',
      'cache-control': 'public, max-age=300',
    },
  });
};
