import { describe, expect, test } from 'bun:test';
import { parsePublicJob } from '../src/lib/jobs';
import { escapeHtml, isSafeHttpUrl, renderSafeMarkdown, sanitizeText } from '../src/lib/safeText';
import { serializeJsonLd } from '../src/lib/seo';
import {
  applySecurityHeaders,
  contentSecurityPolicy,
  securityHeaders,
} from '../src/lib/server/security';
import { redactText } from '../src/lib/server/redaction';
import { makeRawJob } from './fixtures/jobs';

const NOW = new Date('2026-12-19T12:00:00Z');
const XSS = '<script>alert("x")</script><img src=x onerror=alert(1)>';

describe('XSS output sanitization', () => {
  test('escapes user/JD text for HTML and safe markdown rendering', () => {
    const html = escapeHtml(XSS);
    expect(html).not.toContain('<script');
    expect(html).not.toContain('<img');
    expect(html).toContain('&lt;script&gt;');
    expect(html).toContain('&quot;x&quot;');

    const rendered = renderSafeMarkdown(`${XSS} **bold** \`code\``);
    expect(rendered).not.toContain('<script');
    expect(rendered).not.toContain('<img');
    expect(rendered).toContain('&lt;script&gt;');
    expect(rendered).toContain('<strong>bold</strong>');
    expect(rendered).toContain('<code>code</code>');
    expect(sanitizeText('ok\u0000text', 100)).toBe('oktext');
    expect(sanitizeText('abcdef', 3)).toBe('abc…');
    expect(isSafeHttpUrl('javascript:alert(1)')).toBe(false);
    expect(isSafeHttpUrl('https://loker.example.test/jobs')).toBe(true);
  });

  test('public job parsing keeps raw HTML/JD as escaped data and JSON-LD cannot break out', () => {
    const job = parsePublicJob(
      makeRawJob({
        title: 'Data Analyst </title><script>alert(1)</script>',
        summary: XSS,
        company: 'Example <img src=x onerror=1>',
        description: 'RAW_HTML_SHOULD_NOT_APPEAR',
      }),
      NOW,
    );
    expect(job).not.toBeNull();
    expect(JSON.stringify(job)).not.toContain('RAW_HTML_SHOULD_NOT_APPEAR');
    expect(escapeHtml(job?.summary)).not.toContain('<script');
    expect(escapeHtml(job?.title)).not.toContain('</title>');

    const jsonLd = serializeJsonLd({
      title: job?.title,
      description: job?.summary,
      nested: '</script><script>alert(1)</script>',
    });
    expect(jsonLd).not.toContain('</script>');
    expect(jsonLd).not.toContain('<');
    expect(jsonLd).toContain('\\u003c');
  });
});

describe('security headers and CSP', () => {
  test('sets strict baseline headers on responses', () => {
    const headers = new Headers();
    applySecurityHeaders(headers);
    const csp = headers.get('content-security-policy') ?? '';
    expect(csp).toContain("default-src 'self'");
    expect(csp).toContain("object-src 'none'");
    expect(csp).toContain("frame-ancestors 'none'");
    expect(csp).toContain("base-uri 'self'");
    expect(csp).toContain("form-action 'self'");
    expect(csp).toContain("script-src 'self'");
    expect(csp).toContain('upgrade-insecure-requests');
    expect(headers.get('x-content-type-options')).toBe('nosniff');
    expect(headers.get('x-frame-options')).toBe('DENY');
    expect(headers.get('referrer-policy')).toBe('strict-origin-when-cross-origin');
    expect(contentSecurityPolicy({ dev: true })).toContain("connect-src 'self' ws: wss:");
    expect(securityHeaders()['permissions-policy']).toContain('camera=()');
  });
});

describe('telemetry redaction', () => {
  test('redacts emails and bearer tokens from log text', () => {
    const email = ['person', 'example.test'].join('@');
    const token = 'Bearer ' + 'x'.repeat(16);
    const redacted = redactText(`contact ${email} with ${token}`);
    expect(redacted).not.toContain(email);
    expect(redacted).not.toContain('x'.repeat(16));
    expect(redacted).toContain('[email]');
    expect(redacted).toContain('[redacted]');
  });
});
