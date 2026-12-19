import type { Handle, HandleServerError } from '@sveltejs/kit/hooks';
import { SpanKind, SpanStatusCode } from '@opentelemetry/api';
import {
  extractParentContext,
  getTelemetry,
  normalizeRoute,
  type LogFields,
} from './lib/server/telemetry';
import { applySecurityHeaders } from './lib/server/security';
import { resolveSession } from './lib/server/go';

const telemetry = getTelemetry('loker-app');

function isPageRequest(pathname: string, method: string): boolean {
  if (method !== 'GET') return false;
  if (!pathname || pathname === '/') return true;
  if (pathname.startsWith('/api/') || pathname.startsWith('/_app/')) return false;
  if (pathname === '/metrics' || pathname === '/healthz' || pathname === '/robots.txt') return false;
  return !/\.[a-z0-9]+$/i.test(pathname);
}

export const handle: Handle = async ({ event, resolve }) => {
  const pathname = event.url.pathname;
  if (pathname === '/metrics') {
    const response = await resolve(event);
    applySecurityHeaders(response.headers, { dev: process.env.NODE_ENV !== 'production' });
    return response;
  }

  const method = event.request.method;
  const route = normalizeRoute(event.route.id || pathname);
  const parent = extractParentContext(event.request.headers);
  const started = performance.now();

  return telemetry.tracer.startActiveSpan(
    `${method} ${route}`,
    {
      kind: SpanKind.SERVER,
      attributes: {
        'http.request.method': method,
        'http.route': route,
      },
    },
    parent,
    async (span) => {
      let status = 500;
      let errorType: string | undefined;
      try {
        event.locals.user = null;
        if (isPageRequest(pathname, method)) {
          event.locals.user = await resolveSession(event);
        }
        const response = await resolve(event);
        status = response.status;
        applySecurityHeaders(response.headers, { dev: process.env.NODE_ENV !== 'production' });
        return response;
      } catch (error) {
        errorType = error instanceof Error ? error.name : 'Error';
        span.setAttribute('error.type', errorType);
        span.setStatus({ code: SpanStatusCode.ERROR, message: errorType });
        throw error;
      } finally {
        const durationSeconds = (performance.now() - started) / 1000;
        span.setAttribute('http.response.status_code', status);
        if (status >= 500) {
          span.setStatus({ code: SpanStatusCode.ERROR });
        }
        try {
          telemetry.metrics.recordHttp(method, route, status, durationSeconds);
          const fields: LogFields = {
            method,
            route,
            status,
            duration_ms: Math.round(durationSeconds * 1000 * 1000) / 1000,
          };
          if (errorType) fields.error_type = errorType;
          if (status >= 500) {
            telemetry.logger.error('http request', fields);
          } else {
            telemetry.logger.info('http request', fields);
          }
        } finally {
          span.end();
        }
      }
    },
  );
};

export const handleError: HandleServerError = ({ error, event }) => {
  const errorType = error instanceof Error ? error.name : 'Error';
  telemetry.logger.error('unhandled server error', {
    method: event.request.method,
    route: normalizeRoute(event.route.id || event.url.pathname),
    error_type: errorType,
  });
  return { message: 'Internal error' };
};
