import { getTelemetry } from '../../lib/server/telemetry';

export const prerender = false;

export const GET = async () => {
  const telemetry = getTelemetry('loker-app');
  return new Response(await telemetry.metrics.render(), {
    headers: {
      'content-type': telemetry.metrics.contentType,
      'cache-control': 'no-store',
    },
  });
};
