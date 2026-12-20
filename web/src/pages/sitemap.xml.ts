import type { APIRoute } from 'astro';
import { fetchPublicJobs, getSiteOrigin } from '../lib/api';
import { buildSitemapXml } from '../lib/seo';
import type { PublicJob } from '../lib/jobs';

export const prerender = false;

export const GET: APIRoute = async ({ url }) => {
  const origin = getSiteOrigin(url);
  let jobs: PublicJob[] = [];
  try {
    jobs = await fetchPublicJobs({ limit: 100 });
  } catch {
    jobs = [];
  }
  return new Response(buildSitemapXml(jobs, origin), {
    headers: {
      'content-type': 'application/xml; charset=utf-8',
      'cache-control': 'public, max-age=300',
    },
  });
};
