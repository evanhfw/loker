import { describe, expect, test } from 'bun:test';
import { SpanKind } from '@opentelemetry/api';
import { InMemorySpanExporter } from '@opentelemetry/sdk-trace';
import {
  createLogger,
  createMetrics,
  createTelemetry,
  extractParentContext,
  injectTraceHeaders,
  loadConfig,
  normalizeRoute,
  type ServerTelemetry,
} from '../src/lib/server/telemetry';

const okEnv = {
  APP_ENV: 'staging',
  APP_VERSION: '1.2.3',
  OTEL_EXPORTER_OTLP_ENDPOINT: 'http://alloy:4318/',
};

describe('loadConfig', () => {
  test('normalizes service/env/version and builds traces url', () => {
    const cfg = loadConfig('loker-web', okEnv);
    expect(cfg.service).toBe('loker-web');
    expect(cfg.env).toBe('staging');
    expect(cfg.version).toBe('1.2.3');
    expect(cfg.tracesUrl).toBe('http://alloy:4318/v1/traces');
    expect(cfg.exporterEnabled).toBe(true);
  });

  test('supports service override and per-signal traces endpoint', () => {
    const cfg = loadConfig('loker-web', {
      OTEL_SERVICE_NAME: 'loker-web-canary',
      OTEL_EXPORTER_OTLP_TRACES_ENDPOINT: 'http://alloy:4318/custom',
      APP_ENV: 'prod',
    });
    expect(cfg.service).toBe('loker-web-canary');
    expect(cfg.env).toBe('production');
    expect(cfg.tracesUrl).toBe('http://alloy:4318/custom');
  });

  test('disables cleanly for local/dev', () => {
    expect(loadConfig('loker-web', {}).exporterEnabled).toBe(false);
    expect(
      loadConfig('loker-web', { ...okEnv, OTEL_SDK_DISABLED: 'true' }).exporterEnabled,
    ).toBe(false);
    expect(
      loadConfig('loker-web', { ...okEnv, OTEL_TRACES_EXPORTER: 'none' }).exporterEnabled,
    ).toBe(false);
    expect(loadConfig('loker-web', { APP_ENV: 'test' }).env).toBe('test');
  });
});

describe('normalizeRoute', () => {
  test('keeps route templates low-cardinality', () => {
    expect(normalizeRoute('/')).toBe('/');
    expect(normalizeRoute('/login')).toBe('/login');
    expect(normalizeRoute('/jobs/12345')).toBe('/jobs/:id');
    expect(normalizeRoute('/users/0f8fad5b-d9cb-469f-a165-70867728950e')).toBe('/users/:id');
  });
});

describe('logger and metrics', () => {
  test('writes JSON with service labels and allowlisted fields only', () => {
    const cfg = loadConfig('loker-web', okEnv);
    const lines: string[] = [];
    const logger = createLogger(cfg, (line) => lines.push(line));
    logger.info('http request', {
      method: 'GET',
      route: '/',
      status: 200,
      duration_ms: 1.5,
      email: 'secret@example.com',
      cv_text: 'private',
    });
    const entry = JSON.parse(lines[0] ?? '{}');
    expect(entry.service).toBe('loker-web');
    expect(entry.env).toBe('staging');
    expect(entry.version).toBe('1.2.3');
    expect(entry.method).toBe('GET');
    expect(entry.route).toBe('/');
    expect(entry.status).toBe(200);
    expect(entry.email).toBeUndefined();
    expect(entry.cv_text).toBeUndefined();
    expect(lines[0]).not.toContain('secret@example.com');
  });

  test('records HTTP metrics with service/env default labels', async () => {
    const cfg = loadConfig('loker-web', okEnv);
    const metrics = createMetrics(cfg);
    metrics.recordHttp('GET', '/', 200, 0.01);
    const text = await metrics.render();
    expect(text).toContain('loker_http_requests_total');
    expect(text).toContain('service="loker-web"');
    expect(text).toContain('env="staging"');
    expect(text).toContain('route="/"');
    expect(text).toContain('status="200"');
    expect(text).toContain('loker_http_request_duration_seconds_bucket');
  });
});

describe('tracing', () => {
  test('continues incoming traceparent, injects outbound headers, correlates logs', async () => {
    const exporter = new InMemorySpanExporter();
    const lines: string[] = [];
    const telemetry: ServerTelemetry = createTelemetry('loker-web', okEnv, {
      spanExporter: exporter,
      setGlobal: false,
      stream: (line) => lines.push(line),
    });
    try {
      const traceId = '4bf92f3577b34da6a3ce929d0e0e4736';
      const parentSpanId = '00f067aa0ba902b7';
      const parent = extractParentContext(
        new Headers({ traceparent: `00-${traceId}-${parentSpanId}-01` }),
      );
      let childSpanId = '';
      await telemetry.tracer.startActiveSpan(
        'GET /api/status',
        { kind: SpanKind.SERVER, attributes: { 'http.route': '/api/status' } },
        parent,
        (span) => {
          childSpanId = span.spanContext().spanId;
          const headers = injectTraceHeaders({ accept: 'application/json' });
          expect(headers.traceparent).toMatch(
            new RegExp(`^00-${traceId}-${childSpanId}-[0-9a-f]{2}$`),
          );
          expect(headers.traceparent).not.toContain(parentSpanId);
          telemetry.logger.info('http request', { method: 'GET', route: '/api/status', status: 200 });
          span.end();
        },
      );
      await telemetry.forceFlush();
      const spans = exporter.getFinishedSpans();
      expect(spans).toHaveLength(1);
      expect(spans[0].name).toBe('GET /api/status');
      expect(spans[0].spanContext().traceId).toBe(traceId);
      expect(spans[0].parentSpanContext?.spanId).toBe(parentSpanId);
      expect(spans[0].attributes['http.route']).toBe('/api/status');
      const logEntry = JSON.parse(lines[0] ?? '{}');
      expect(logEntry.trace_id).toBe(traceId);
      expect(logEntry.span_id).toBe(childSpanId);
    } finally {
      await telemetry.shutdown();
    }
  });

  test('disabled mode creates no provider and logs without trace ids', async () => {
    const lines: string[] = [];
    const telemetry = createTelemetry(
      'loker-web',
      { OTEL_SDK_DISABLED: 'true' },
      { setGlobal: false, stream: (line) => lines.push(line) },
    );
    expect(telemetry.enabled).toBe(false);
    expect(telemetry.provider).toBeUndefined();
    telemetry.logger.info('http request', { method: 'GET', route: '/', status: 200 });
    const entry = JSON.parse(lines[0] ?? '{}');
    expect(entry.trace_id).toBeUndefined();
    expect(entry.service).toBe('loker-web');
    await telemetry.shutdown();
  });
});
