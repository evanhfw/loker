export interface SecurityHeaderOptions {
	dev?: boolean;
}

export function contentSecurityPolicy(options: SecurityHeaderOptions = {}): string {
	// SvelteKit's inline hydration bootstrap needs 'unsafe-inline' unless nonce
	// hashing is configured; all other script sources remain same-origin only.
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
