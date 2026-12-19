import { describe, expect, test } from 'bun:test';
import {
	GoClient,
	goOrigin,
	parseCookieHeader,
	publicApiBase,
	publicAppOrigin,
	userFacingError,
	type CookieOptions,
	type CookieSink,
} from '../src/lib/server/go';

function recordingSink() {
	const set: { name: string; value: string; options: CookieOptions }[] = [];
	const deleted: { name: string; options: CookieOptions }[] = [];
	const sink: CookieSink = {
		set: (name, value, options) => set.push({ name, value, options }),
		delete: (name, options) => deleted.push({ name, options }),
	};
	return { sink, set, deleted };
}

describe('GoClient cookies and CSRF', () => {
	test('fetches csrf cookie, forwards it, and tracks rotated cookies', async () => {
		const requests: { url: string; method: string; headers: Headers }[] = [];
		const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
			const url = String(input);
			const headers = new Headers(init?.headers);
			requests.push({ url, method: init?.method ?? 'GET', headers });
			if (url.endsWith('/v1/auth/csrf')) {
				const responseHeaders = new Headers();
				responseHeaders.append(
					'set-cookie',
					'loker_csrf=csrf-abc.sig; Path=/; Domain=.loker.example.com; Max-Age=3600; SameSite=Lax',
				);
				return new Response(JSON.stringify({ csrf_token: 'csrf-abc.sig' }), {
					status: 200,
					headers: responseHeaders,
				});
			}
			if (url.endsWith('/v1/me/preferences')) {
				const responseHeaders = new Headers();
				responseHeaders.append(
					'set-cookie',
					'loker_csrf=csrf-new.sig; Path=/; Domain=.loker.example.com; HttpOnly; Max-Age=3600; SameSite=Lax',
				);
				return new Response(JSON.stringify({ version: 3 }), {
					status: 200,
					headers: responseHeaders,
				});
			}
			return new Response(JSON.stringify({ error: 'not found' }), { status: 404 });
		}) as typeof fetch;
		const { sink, set } = recordingSink();
		const client = new GoClient({
			origin: 'http://api.test',
			cookieHeader: 'loker_session=session-token',
			sink,
			fetchImpl,
		});
		const result = await client.json<{ version: number }>(
			'PATCH',
			'/v1/me/preferences',
			{ body: { version: 2 }, csrf: true },
		);
		expect(result.ok).toBe(true);
		expect(requests).toHaveLength(2);
		expect(requests[0].url).toContain('/v1/auth/csrf');
		expect(requests[0].headers.get('cookie')).toBe('loker_session=session-token');
		expect(requests[1].method).toBe('PATCH');
		expect(requests[1].headers.get('x-csrf-token')).toBe('csrf-abc.sig');
		expect(requests[1].headers.get('cookie')).toContain('loker_session=session-token');
		expect(requests[1].headers.get('cookie')).toContain('loker_csrf=csrf-abc.sig');
		expect(requests[1].headers.get('content-type')).toBe('application/json');
		expect(set.some((c) => c.name === 'loker_csrf' && c.value === 'csrf-new.sig')).toBe(true);
		expect(set.find((c) => c.name === 'loker_csrf')?.options.domain).toBe('loker.example.com');
		expect(set.find((c) => c.name === 'loker_csrf')?.options.secure).toBe(false);
	});

	test('handles expired cookies and network failures without throwing', async () => {
		const { sink, deleted } = recordingSink();
		const fetchImpl = (async () => {
			const responseHeaders = new Headers();
			responseHeaders.append('set-cookie', 'loker_session=; Path=/; Max-Age=-1');
			return new Response(JSON.stringify({ error: 'unauthenticated' }), {
				status: 401,
				headers: responseHeaders,
			});
		}) as typeof fetch;
		const client = new GoClient({
			origin: 'http://api.test',
			cookieHeader: 'loker_session=expired',
			sink,
			fetchImpl,
		});
		const unauthorized = await client.json('GET', '/v1/auth/session');
		expect(unauthorized.ok).toBe(false);
		expect(unauthorized.status).toBe(401);
		expect(unauthorized.error).toContain('session expired');
		expect(deleted.some((c) => c.name === 'loker_session')).toBe(true);
		expect(client.hasCookie('loker_session')).toBe(false);

		const failing = new GoClient({
			origin: 'http://api.test',
			fetchImpl: (async () => {
				throw new TypeError('network down');
			}) as typeof fetch,
		});
		const network = await failing.json('POST', '/api/app/auth/logout', { csrf: true });
		expect(network.ok).toBe(false);
		expect(network.status).toBe(503);
		expect(network.error).toContain('unavailable');
	});

	test('maps API errors to safe user-facing messages', () => {
		expect(userFacingError(400, { error: 'replace placeholder values before approving' })).toContain(
			'placeholder',
		);
		expect(userFacingError(429, null)).toContain('Too many');
		expect(userFacingError(429, { error: 'llm_spend_capped', message: 'Daily AI usage limit reached.' })).toBe(
			'Daily AI usage limit reached.',
		);
		expect(userFacingError(504, { error: 'llm_timeout' })).toContain('took too long');
		expect(userFacingError(500, null)).toContain('temporarily unavailable');
		expect(userFacingError(503, { error: 'cv storage unavailable' })).toContain('CV storage');
		expect(userFacingError(403, null)).toContain('could not be verified');
	});
});

describe('cookie and env helpers', () => {
	test('parses cookie header without decoding tokens', () => {
		const jar = parseCookieHeader('loker_session=a.b; loker_csrf=c.d%3D; other=1');
		expect(jar.get('loker_session')).toBe('a.b');
		expect(jar.get('loker_csrf')).toBe('c.d%3D');
		expect(jar.get('other')).toBe('1');
		expect(parseCookieHeader(null).size).toBe(0);
	});

	test('resolves origins from env with safe fallback', () => {
		expect(goOrigin({ GO_API_URL: 'http://api:8080/', PUBLIC_API_ORIGIN: 'https://api.example' })).toBe(
			'http://api:8080',
		);
		expect(goOrigin({ GO_API_URL: 'javascript:bad' })).toBe('http://127.0.0.1:8080');
		expect(publicApiBase({ PUBLIC_API_ORIGIN: 'https://api.example/' })).toBe('https://api.example');
		expect(publicApiBase({ PUBLIC_API_ORIGIN: 'ftp://bad' })).toBe('');
		expect(publicAppOrigin('http://localhost:5173', { PUBLIC_APP_ORIGIN: 'https://app.example' })).toBe(
			'https://app.example',
		);
		expect(publicAppOrigin('http://localhost:5173/', {})).toBe('http://localhost:5173');
	});
});
