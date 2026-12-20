import type { APIRoute } from 'astro';
import { getTelemetry } from '../server/telemetry';

export const GET: APIRoute = async () => {
  const telemetry = getTelemetry('loker-web');
  return new Response(await telemetry.metrics.render(), {
    headers: {
      'content-type': telemetry.metrics.contentType,
      'cache-control': 'no-store',
    },
  });
};
