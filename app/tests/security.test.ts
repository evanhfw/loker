import { describe, expect, test } from 'bun:test';
import { escapeHtml, renderSafeMarkdown, sanitizeText } from '../src/lib/safeText';
import {
	applySecurityHeaders,
	contentSecurityPolicy,
	securityHeaders,
} from '../src/lib/server/security';
import { redactText } from '../src/lib/server/redaction';

const XSS = '<script>alert("x")</script><img src=x onerror=alert(1)>';

describe('XSS output sanitization', () => {
	test('escapes untrusted CV/fact text and renders only safe markdown subset', () => {
		const html = escapeHtml(XSS);
		expect(html).not.toContain('<script');
		expect(html).not.toContain('<img');
		expect(html).toContain('&lt;script&gt;');
		const rendered = renderSafeMarkdown(`${XSS}\n**Strong** \`inline\``);
		expect(rendered).not.toContain('<script');
		expect(rendered).not.toContain('<img');
		expect(rendered).toContain('&lt;script&gt;');
		expect(rendered).toContain('<strong>Strong</strong>');
		expect(rendered).toContain('<code>inline</code>');
		expect(sanitizeText('a\u0000b\u001fc')).toBe('abc');
	});
});

describe('security headers and CSP', () => {
	test('sets CSP and baseline headers including SvelteKit-safe script policy', () => {
		const headers = new Headers();
		applySecurityHeaders(headers, { dev: false });
		const csp = headers.get('content-security-policy') ?? '';
		expect(csp).toContain("default-src 'self'");
		expect(csp).toContain("object-src 'none'");
		expect(csp).toContain("frame-ancestors 'none'");
		expect(csp).toContain("base-uri 'self'");
		expect(csp).toContain("form-action 'self'");
		expect(csp).toContain("script-src 'self' 'unsafe-inline'");
		expect(csp).toContain('upgrade-insecure-requests');
		expect(headers.get('x-content-type-options')).toBe('nosniff');
		expect(headers.get('x-frame-options')).toBe('DENY');
		expect(contentSecurityPolicy({ dev: true })).toContain("connect-src 'self' ws: wss:");
		expect(securityHeaders()['referrer-policy']).toBe('strict-origin-when-cross-origin');
	});
});

describe('telemetry redaction', () => {
	test('redacts email addresses and bearer tokens', () => {
		const email = ['user', 'example.test'].join('@');
		const token = 'Bearer ' + 'y'.repeat(16);
		const redacted = redactText(`failed ${email} ${token}`);
		expect(redacted).not.toContain(email);
		expect(redacted).not.toContain('y'.repeat(16));
		expect(redacted).toContain('[email]');
		expect(redacted).toContain('[redacted]');
	});
});
