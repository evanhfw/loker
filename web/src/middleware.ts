import { defineMiddleware } from 'astro:middleware';
import { SpanKind, SpanStatusCode } from '@opentelemetry/api';
import {
  extractParentContext,
  getTelemetry,
  normalizeRoute,
  type LogFields,
} from './server/telemetry';
import { applySecurityHeaders } from './lib/server/security';

export const onRequest = defineMiddleware(async (astroContext, next) => {
  const pathname = astroContext.url.pathname;
  if (pathname === '/metrics') {
    return next();
  }

  const telemetry = getTelemetry('loker-web');
  const method = astroContext.request.method;
  const route = normalizeRoute(astroContext.routePattern || pathname);
  const parent = extractParentContext(astroContext.request.headers);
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
        let response = await next();
        status = response.status;
        try {
          applySecurityHeaders(response.headers, { dev: process.env.NODE_ENV !== 'production' });
        } catch {
          const headers = new Headers(response.headers);
          applySecurityHeaders(headers, { dev: process.env.NODE_ENV !== 'production' });
          response = new Response(response.body, {
            status: response.status,
            statusText: response.statusText,
            headers,
          });
        }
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
});
