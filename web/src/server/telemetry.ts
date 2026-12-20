import {
  context,
  isSpanContextValid,
  propagation,
  SpanStatusCode,
  trace,
  type Span,
  type Tracer,
} from '@opentelemetry/api';
import { AsyncLocalStorageContextManager } from '@opentelemetry/context-async-hooks';
import { W3CTraceContextPropagator } from '@opentelemetry/core';
import { OTLPTraceExporter } from '@opentelemetry/exporter-trace-otlp-http';
import { resourceFromAttributes } from '@opentelemetry/resources';
import {
  BatchSpanProcessor,
  TracerProvider,
  type SpanExporter,
} from '@opentelemetry/sdk-trace';
import { Counter, Histogram, Registry } from 'prom-client';
import { redactField, redactText } from '../lib/server/redaction';

export type LogLevel = 'info' | 'error';

export interface ServiceConfig {
  service: string;
  env: string;
  version: string;
  tracesUrl: string | null;
  exporterEnabled: boolean;
}

export interface LogFields {
  method?: string;
  route?: string;
  status?: number;
  duration_ms?: number;
  error_type?: string;
  upstream?: string;
  [key: string]: unknown;
}

export interface ServerLogger {
  info(message: string, fields?: LogFields): void;
  error(message: string, fields?: LogFields): void;
}

export interface ServerMetrics {
  registry: Registry;
  contentType: string;
  recordHttp(method: string, route: string, status: number, durationSeconds: number): void;
  render(): Promise<string>;
}

export interface ServerTelemetry {
  config: ServiceConfig;
  enabled: boolean;
  tracer: Tracer;
  metrics: ServerMetrics;
  logger: ServerLogger;
  provider?: TracerProvider;
  forceFlush(): Promise<void>;
  shutdown(): Promise<void>;
}

export interface CreateTelemetryOptions {
  spanExporter?: SpanExporter;
  setGlobal?: boolean;
  stream?: (line: string) => void;
}

const SAFE_LOG_FIELDS: Record<string, true> = {
  method: true,
  route: true,
  status: true,
  duration_ms: true,
  error_type: true,
  upstream: true,
  port: true,
};

const METRICS_CONTENT_TYPE = 'text/plain; version=0.0.4; charset=utf-8';
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const NUM_RE = /^\d+$/;

let contextManagerInstalled = false;

export function normalizeEnv(raw?: string): string {
  const value = (raw || '').trim().toLowerCase();
  if (value === 'prod' || value === 'production') return 'production';
  if (value === 'stage' || value === 'staging') return 'staging';
  if (value === 'test' || value === 'testing') return 'test';
  return 'development';
}

function envTruthy(value?: string): boolean {
  return ['1', 'true', 'yes', 'on'].includes((value || '').trim().toLowerCase());
}

function tracesUrlFor(endpoint?: string, tracesEndpoint?: string): string | null {
  const exact = (tracesEndpoint || '').trim();
  if (exact) return exact;
  const base = (endpoint || '').trim().replace(/\/+$/, '');
  if (!base) return null;
  return base.endsWith('/v1/traces') ? base : `${base}/v1/traces`;
}

export function loadConfig(
  defaultService: string,
  source: Record<string, string | undefined> = process.env,
): ServiceConfig {
  const service = (source.OTEL_SERVICE_NAME || '').trim() || defaultService;
  const env = normalizeEnv(source.APP_ENV || source.DEPLOY_ENV || 'development');
  const version = (source.APP_VERSION || source.SERVICE_VERSION || '').trim() || 'dev';
  const tracesUrl = tracesUrlFor(
    source.OTEL_EXPORTER_OTLP_ENDPOINT,
    source.OTEL_EXPORTER_OTLP_TRACES_ENDPOINT,
  );
  const disabled =
    envTruthy(source.OTEL_SDK_DISABLED) ||
    (source.OTEL_TRACES_EXPORTER || '').trim().toLowerCase() === 'none';
  return {
    service,
    env,
    version,
    tracesUrl,
    exporterEnabled: Boolean(tracesUrl) && !disabled,
  };
}

export function normalizeRoute(pathname: string): string {
  if (!pathname || pathname === '/') return '/';
  const parts = pathname.split('/').filter(Boolean).slice(0, 6);
  if (parts.length === 0) return '/';
  return `/${parts.map((part) => (UUID_RE.test(part) || NUM_RE.test(part) ? ':id' : part)).join('/')}`;
}

export function createLogger(
  config: ServiceConfig,
  stream: (line: string) => void = (line) => {
    process.stdout.write(`${line}\n`);
  },
): ServerLogger {
  const write = (level: LogLevel, message: string, fields?: LogFields): void => {
    const entry: Record<string, unknown> = {
      time: new Date().toISOString(),
      level,
      msg: redactText(message),
      service: config.service,
      env: config.env,
      version: config.version,
    };
    const activeSpan = trace.getSpan(context.active());
    if (activeSpan) {
      const spanContext = activeSpan.spanContext();
      if (isSpanContextValid(spanContext)) {
        entry.trace_id = spanContext.traceId;
        entry.span_id = spanContext.spanId;
      }
    }
    for (const [key, value] of Object.entries(fields || {})) {
      if (value !== undefined && SAFE_LOG_FIELDS[key]) {
        entry[key] = redactField(value);
      }
    }
    stream(JSON.stringify(entry));
  };
  return {
    info: (message, fields) => write('info', message, fields),
    error: (message, fields) => write('error', message, fields),
  };
}

export function createMetrics(config: ServiceConfig): ServerMetrics {
  const registry = new Registry();
  registry.setDefaultLabels({ service: config.service, env: config.env });
  const requests = new Counter({
    name: 'loker_http_requests_total',
    help: 'Total HTTP requests handled by Loker services.',
    labelNames: ['method', 'route', 'status'],
    registers: [registry],
  });
  const duration = new Histogram({
    name: 'loker_http_request_duration_seconds',
    help: 'HTTP request duration in seconds.',
    labelNames: ['method', 'route'],
    buckets: [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10],
    registers: [registry],
  });
  return {
    registry,
    contentType: METRICS_CONTENT_TYPE,
    recordHttp(method, route, status, durationSeconds) {
      const routeLabel = route || 'unmatched';
      requests.inc({ method, route: routeLabel, status: String(status) });
      duration.observe({ method, route: routeLabel }, Math.max(durationSeconds, 0));
    },
    render: () => registry.metrics(),
  };
}

export function extractParentContext(headers: Headers) {
  const carrier: Record<string, string> = {};
  const traceparent = headers.get('traceparent');
  const tracestate = headers.get('tracestate');
  if (traceparent) carrier.traceparent = traceparent;
  if (tracestate) carrier.tracestate = tracestate;
  return propagation.extract(context.active(), carrier);
}

export function injectTraceHeaders(headers: Record<string, string> = {}): Record<string, string> {
  const carrier: Record<string, string> = { ...headers };
  propagation.inject(context.active(), carrier);
  return carrier;
}

function installContextManager(): void {
  if (contextManagerInstalled) return;
  const manager = new AsyncLocalStorageContextManager();
  manager.enable();
  context.setGlobalContextManager(manager);
  contextManagerInstalled = true;
}

export function createTelemetry(
  defaultService: string,
  source: Record<string, string | undefined> = process.env,
  options: CreateTelemetryOptions = {},
): ServerTelemetry {
  const config = loadConfig(defaultService, source);
  propagation.setGlobalPropagator(new W3CTraceContextPropagator());
  installContextManager();

  const metrics = createMetrics(config);
  const logger = createLogger(config, options.stream);

  if (!config.exporterEnabled && !options.spanExporter) {
    return {
      config,
      enabled: false,
      tracer: trace.getTracer(config.service, config.version),
      metrics,
      logger,
      forceFlush: async () => undefined,
      shutdown: async () => undefined,
    };
  }

  const exporter =
    options.spanExporter ??
    new OTLPTraceExporter({
      url: config.tracesUrl ?? undefined,
      timeoutMillis: 5000,
    });
  const provider = new TracerProvider({
    resource: resourceFromAttributes({
      'service.name': config.service,
      'service.version': config.version,
      'deployment.environment.name': config.env,
    }),
    spanProcessors: [
      new BatchSpanProcessor({
        exporter,
        scheduledDelayMillis: 1000,
        maxQueueSize: 2048,
        exportTimeoutMillis: 5000,
      }),
    ],
  });
  if (options.setGlobal !== false) {
    trace.setGlobalTracerProvider(provider);
  }
  return {
    config,
    enabled: true,
    tracer: provider.getTracer(config.service, config.version),
    metrics,
    logger,
    provider,
    forceFlush: () => provider.forceFlush(),
    shutdown: () => provider.shutdown(),
  };
}

let singleton: ServerTelemetry | undefined;

export function getTelemetry(
  defaultService: string,
  source: Record<string, string | undefined> = process.env,
): ServerTelemetry {
  if (!singleton) {
    singleton = createTelemetry(defaultService, source);
  }
  return singleton;
}

export function markSpanError(span: Span, errorType: string): void {
  span.setAttribute('error.type', errorType);
  span.setStatus({ code: SpanStatusCode.ERROR, message: errorType });
}
