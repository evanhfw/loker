import type { APIRoute } from 'astro';
import { SpanKind, SpanStatusCode } from '@opentelemetry/api';
import { getTelemetry, injectTraceHeaders } from '../../server/telemetry';

const GO_API_URL = (process.env.GO_API_URL || 'http://127.0.0.1:8080').replace(/\/+$/, '');

export const GET: APIRoute = async () => {
  const telemetry = getTelemetry('loker-web');
  let host = '';
  try {
    host = new URL(GO_API_URL).hostname;
  } catch {
    host = '';
  }

  return telemetry.tracer.startActiveSpan(
    'GET /api/v1/status',
    {
      kind: SpanKind.CLIENT,
      attributes: {
        'http.request.method': 'GET',
        'server.address': host,
        'url.path': '/api/v1/status',
      },
    },
    async (span) => {
      try {
        const headers = injectTraceHeaders({ accept: 'application/json' });
        const upstream = await fetch(`${GO_API_URL}/api/v1/status`, {
          headers,
          signal: AbortSignal.timeout(3000),
        });
        span.setAttribute('http.response.status_code', upstream.status);
        if (upstream.status >= 500) {
          span.setStatus({ code: SpanStatusCode.ERROR });
        }
        const body = await upstream.text();
        return new Response(body, {
          status: upstream.status,
          headers: {
            'content-type': upstream.headers.get('content-type') || 'application/json',
            'cache-control': 'no-store',
          },
        });
      } catch (error) {
        const errorType = error instanceof Error ? error.name : 'Error';
        span.setAttribute('error.type', errorType);
        span.setStatus({ code: SpanStatusCode.ERROR, message: errorType });
        return new Response(
          JSON.stringify({ status: 'unavailable', service: 'loker-web' }),
          {
            status: 502,
            headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
          },
        );
      } finally {
        span.end();
      }
    },
  );
};
