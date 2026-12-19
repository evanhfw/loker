import type { Cookies } from '@sveltejs/kit';
import type { User } from '../types';

export interface CookieOptions {
	path?: string;
	domain?: string;
	httpOnly?: boolean;
	secure?: boolean;
	sameSite?: 'lax' | 'strict' | 'none';
	maxAge?: number;
	expires?: Date;
}

export interface CookieSink {
	set(name: string, value: string, options: CookieOptions): void;
	delete(name: string, options: CookieOptions): void;
}

export interface GoClientOptions {
	origin: string;
	cookieHeader?: string | null;
	sink?: CookieSink;
	fetchImpl?: typeof fetch;
	timeoutMs?: number;
}

export interface GoJsonResult<T> {
	ok: boolean;
	status: number;
	data: T | null;
	error: string | null;
}

interface GoRequestOptions {
	body?: unknown;
	rawBody?: BodyInit;
	headers?: Record<string, string>;
	csrf?: boolean;
	redirect?: RequestRedirect;
	timeoutMs?: number;
}

export class GoRequestError extends Error {
	status: number;
	constructor(message: string, status = 503) {
		super(message);
		this.name = 'GoRequestError';
		this.status = status;
	}
}

function isHttpOrigin(value: string): boolean {
	try {
		const url = new URL(value);
		return (url.protocol === 'http:' || url.protocol === 'https:') && url.host !== '';
	} catch {
		return false;
	}
}

export function goOrigin(source: Record<string, string | undefined> = process.env): string {
	const raw = (source.GO_API_URL || source.PUBLIC_API_ORIGIN || '').trim().replace(/\/+$/, '');
	return isHttpOrigin(raw) ? raw : 'http://127.0.0.1:8080';
}

export function publicApiBase(source: Record<string, string | undefined> = process.env): string {
	const raw = (source.PUBLIC_API_ORIGIN || '').trim().replace(/\/+$/, '');
	return isHttpOrigin(raw) ? raw : '';
}

export function publicWebOrigin(source: Record<string, string | undefined> = process.env): string {
	const raw = (source.PUBLIC_WEB_ORIGIN || '').trim().replace(/\/+$/, '');
	return isHttpOrigin(raw) ? raw : '';
}

export function publicAppOrigin(
	fallbackOrigin: string,
	source: Record<string, string | undefined> = process.env,
): string {
	const raw = (source.PUBLIC_APP_ORIGIN || '').trim().replace(/\/+$/, '');
	return isHttpOrigin(raw) ? raw : fallbackOrigin.replace(/\/+$/, '');
}

export function parseCookieHeader(header: string | null | undefined): Map<string, string> {
	const jar = new Map<string, string>();
	if (!header) return jar;
	for (const part of header.split(';')) {
		const index = part.indexOf('=');
		if (index <= 0) continue;
		const name = part.slice(0, index).trim();
		const value = part.slice(index + 1).trim();
		if (name) jar.set(name, value);
	}
	return jar;
}

function splitSetCookies(headers: Headers): string[] {
	const extended = headers as Headers & { getSetCookie?: () => string[] };
	if (typeof extended.getSetCookie === 'function') return extended.getSetCookie();
	const combined = headers.get('set-cookie');
	return combined ? [combined] : [];
}

function parseSetCookie(raw: string): {
	name: string;
	value: string;
	options: CookieOptions;
	expired: boolean;
} | null {
	const parts = raw.split(';').map((part) => part.trim()).filter(Boolean);
	if (parts.length === 0) return null;
	const pair = parts[0] ?? '';
	const eq = pair.indexOf('=');
	if (eq <= 0) return null;
	const name = pair.slice(0, eq).trim();
	const value = pair.slice(eq + 1).trim();
	if (!name) return null;
	let options: CookieOptions = { path: '/' };
	let expired = false;
	let secure = false;
	for (const attr of parts.slice(1)) {
		const idx = attr.indexOf('=');
		const key = (idx >= 0 ? attr.slice(0, idx) : attr).trim().toLowerCase();
		const val = idx >= 0 ? attr.slice(idx + 1).trim() : '';
		if (key === 'path') options = { ...options, path: val || '/' };
		else if (key === 'domain') options = { ...options, domain: val.replace(/^\./, '') || undefined };
		else if (key === 'httponly') options = { ...options, httpOnly: true };
		else if (key === 'secure') secure = true;
		else if (key === 'samesite') {
			const lowered = val.toLowerCase();
			if (lowered === 'lax' || lowered === 'strict' || lowered === 'none') {
				options = { ...options, sameSite: lowered };
			}
		} else if (key === 'max-age') {
			const seconds = Number(val);
			if (Number.isFinite(seconds)) {
				if (seconds <= 0) expired = true;
				else options = { ...options, maxAge: seconds };
			}
		} else if (key === 'expires') {
			const date = new Date(val);
			if (!Number.isNaN(date.getTime())) {
				if (date.getTime() <= Date.now()) expired = true;
				else options = { ...options, expires: date };
			}
		}
	}
	return { name, value, options: { ...options, secure }, expired };
}

export function userFacingError(status: number, payload: unknown): string {
	const apiError =
		payload && typeof payload === 'object' && 'error' in payload && typeof payload.error === 'string'
			? payload.error
			: '';
	const apiMessage =
		payload && typeof payload === 'object' && 'message' in payload && typeof payload.message === 'string'
			? payload.message
			: '';
	if (status === 400) return apiMessage || apiError || 'Please check your input and try again.';
	if (status === 401) return 'Your session expired. Please sign in again.';
	if (status === 403) return 'Your request could not be verified. Refresh and try again.';
	if (status === 404) return apiMessage || apiError || 'That item could not be found.';
	if (status === 409) return apiMessage || apiError || 'This item changed. Refresh and try again.';
	if (status === 413) return 'File must be 2 MB or smaller.';
	if (status === 429) return apiMessage || apiError || 'Too many attempts. Please wait and try again.';
	if (status === 504) return apiMessage || 'The assistant took too long. Please try again.';
	if (status >= 500) {
		if (apiError.includes('storage unavailable')) {
			return 'CV storage is not available right now. Please try again later.';
		}
		return apiMessage || apiError || 'Service is temporarily unavailable. Please try again.';
	}
	return 'Something went wrong. Please try again.';
}

export class GoClient {
	readonly origin: string;
	private jar: Map<string, string>;
	private sink?: CookieSink;
	private fetchImpl: typeof fetch;
	private timeoutMs: number;

	constructor(options: GoClientOptions) {
		this.origin = options.origin.replace(/\/+$/, '');
		this.jar = parseCookieHeader(options.cookieHeader);
		this.sink = options.sink;
		this.fetchImpl = options.fetchImpl ?? fetch;
		this.timeoutMs = options.timeoutMs ?? 8000;
	}

	hasCookie(name: string): boolean {
		return this.jar.has(name);
	}

	cookie(name: string): string | undefined {
		return this.jar.get(name);
	}

	deleteLocalCookie(name: string): void {
		this.jar.delete(name);
		this.sink?.delete(name, { path: '/' });
	}

	private applySetCookies(headers: Headers): void {
		for (const raw of splitSetCookies(headers)) {
			const parsed = parseSetCookie(raw);
			if (!parsed) continue;
			if (parsed.expired) {
				this.jar.delete(parsed.name);
				this.sink?.delete(parsed.name, {
					path: parsed.options.path ?? '/',
					domain: parsed.options.domain,
				});
			} else {
				this.jar.set(parsed.name, parsed.value);
				this.sink?.set(parsed.name, parsed.value, parsed.options);
			}
		}
	}

	private cookieHeaderValue(): string {
		return [...this.jar.entries()].map(([name, value]) => `${name}=${value}`).join('; ');
	}

	private async ensureCsrf(): Promise<string> {
		const existing = this.jar.get('loker_csrf');
		if (existing) return existing;
		let response: Response;
		try {
			const headers: Record<string, string> = { accept: 'application/json' };
			const cookie = this.cookieHeaderValue();
			if (cookie) headers.cookie = cookie;
			response = await this.fetchImpl(`${this.origin}/v1/auth/csrf`, {
				method: 'GET',
				headers,
				signal: AbortSignal.timeout(this.timeoutMs),
			});
		} catch {
			throw new GoRequestError('Service is temporarily unavailable. Please try again.', 503);
		}
		this.applySetCookies(response.headers);
		if (!response.ok) {
			throw new GoRequestError(userFacingError(response.status, null), response.status);
		}
		let token = this.jar.get('loker_csrf') ?? '';
		if (!token) {
			try {
				const body: unknown = await response.json();
				if (
					body &&
					typeof body === 'object' &&
					'csrf_token' in body &&
					typeof body.csrf_token === 'string'
				) {
					token = body.csrf_token;
					this.jar.set('loker_csrf', token);
				}
			} catch {
				// fall through to error below
			}
		}
		if (!token) {
			throw new GoRequestError('Service is temporarily unavailable. Please try again.', 503);
		}
		return token;
	}

	async request(method: string, path: string, options: GoRequestOptions = {}): Promise<Response> {
		const headers: Record<string, string> = {
			accept: 'application/json',
			...(options.headers ?? {}),
		};
		if (options.body !== undefined && !options.rawBody && !headers['content-type']) {
			headers['content-type'] = 'application/json';
		}
		if (options.csrf) {
			headers['x-csrf-token'] = await this.ensureCsrf();
		}
		const cookie = this.cookieHeaderValue();
		if (cookie) headers.cookie = cookie;
		const body =
			options.rawBody ?? (options.body !== undefined ? JSON.stringify(options.body) : undefined);
		const response = await this.fetchImpl(`${this.origin}${path}`, {
			method,
			headers,
			body,
			redirect: options.redirect ?? 'follow',
			signal: AbortSignal.timeout(options.timeoutMs ?? this.timeoutMs),
		});
		this.applySetCookies(response.headers);
		return response;
	}

	async json<T>(method: string, path: string, options: GoRequestOptions = {}): Promise<GoJsonResult<T>> {
		let response: Response;
		try {
			response = await this.request(method, path, options);
		} catch (error) {
			if (error instanceof GoRequestError) {
				return { ok: false, status: error.status, data: null, error: error.message };
			}
			return {
				ok: false,
				status: 503,
				data: null,
				error: 'Service unavailable. Check your connection and try again.',
			};
		}
		let payload: unknown = null;
		const text = await response.text().catch(() => '');
		if (text) {
			try {
				payload = JSON.parse(text);
			} catch {
				payload = null;
			}
		}
		if (!response.ok) {
			return {
				ok: false,
				status: response.status,
				data: null,
				error: userFacingError(response.status, payload),
			};
		}
		return { ok: true, status: response.status, data: payload as T, error: null };
	}
}

type EventForClient = {
	request: Request;
	cookies: Cookies;
};

export function clientFromEvent(event: EventForClient): GoClient {
	return new GoClient({
		origin: goOrigin(),
		cookieHeader: event.request.headers.get('cookie'),
		sink: {
			set: (name, value, options) => {
				event.cookies.set(name, value, options);
			},
			delete: (name, options) => {
				event.cookies.delete(name, options);
			},
		},
	});
}

export async function resolveSession(event: EventForClient): Promise<User | null> {
	try {
		const rawCookie = event.request.headers.get('cookie');
		if (!rawCookie || !rawCookie.includes('loker_session=')) return null;
		const client = clientFromEvent(event);
		const result = await client.json<{ authenticated: boolean; user: User }>(
			'GET',
			'/v1/auth/session',
		);
		if (result.ok && result.data?.authenticated && result.data.user) {
			return result.data.user;
		}
		return null;
	} catch {
		return null;
	}
}
