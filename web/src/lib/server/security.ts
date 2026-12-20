export interface SecurityHeaderOptions {
  /** Development relaxes CSP for Vite HMR websocket/scripts only. */
  dev?: boolean;
}

export function contentSecurityPolicy(options: SecurityHeaderOptions = {}): string {
  // Astro emits small inline island bootstrap scripts; hashes are not wired, so
  // keep 'unsafe-inline' while still blocking remote/eval script injection.
  const scriptSrc = options.dev ? "'self' 'unsafe-inline' 'unsafe-eval'" : "'self' 'unsafe-inline'";
  const connectSrc = options.dev ? "'self' ws: wss:" : "'self'";
  const directives = [
    "default-src 'self'",
    "base-uri 'self'",
    "object-src 'none'",
    "frame-ancestors 'none'",
    "form-action 'self'",
    `script-src ${scriptSrc}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: https:",
    "font-src 'self' data:",
    `connect-src ${connectSrc}`,
    "manifest-src 'self'",
  ];
  if (!options.dev) directives.push('upgrade-insecure-requests');
  return directives.join('; ');
}

export function securityHeaders(options: SecurityHeaderOptions = {}): Record<string, string> {
  return {
    'content-security-policy': contentSecurityPolicy(options),
    'x-content-type-options': 'nosniff',
    'x-frame-options': 'DENY',
    'referrer-policy': 'strict-origin-when-cross-origin',
    'permissions-policy': 'camera=(), microphone=(), geolocation=()',
    'cross-origin-opener-policy': 'same-origin',
    'x-dns-prefetch-control': 'off',
  };
}

export function applySecurityHeaders(
  headers: Headers,
  options: SecurityHeaderOptions = {},
): Headers {
  for (const [name, value] of Object.entries(securityHeaders(options))) {
    headers.set(name, value);
  }
  return headers;
}
