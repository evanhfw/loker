import { goOrigin } from './go';

interface UpstreamEvent {
	request: Request;
}

function apiBase(): string {
	const configured = (process.env.API_BASE_URL || '').trim();
	return configured ? configured.replace(/\/+$/, '') : goOrigin();
}

export async function upstreamFetch(
	event: UpstreamEvent,
	path: string,
	init: RequestInit = {}
): Promise<Response> {
	const headers = new Headers(init.headers);
	const cookie = event.request.headers.get('cookie');
	if (cookie) headers.set('cookie', cookie);
	const csrf = event.request.headers.get('x-csrf-token');
	if (csrf) headers.set('X-CSRF-Token', csrf);
	const contentType = event.request.headers.get('content-type');
	if (contentType && !headers.has('content-type')) headers.set('content-type', contentType);
	const normalizedPath = path.startsWith('/') ? path : `/${path}`;
	return fetch(`${apiBase()}${normalizedPath}`, {
		method: init.method ?? event.request.method,
		headers,
		body: init.body,
		redirect: 'manual'
	});
}

const FORWARD_RESPONSE_HEADERS = [
	'content-type',
	'content-disposition',
	'cache-control',
	'content-security-policy',
	'retry-after',
	'x-tailor-daily-remaining',
	'x-robots-tag'
];

export async function proxyApiRequest(event: UpstreamEvent): Promise<Response> {
	const method = event.request.method.toUpperCase();
	let body: BodyInit | undefined;
	if (method !== 'GET' && method !== 'HEAD') {
		const raw = await event.request.arrayBuffer();
		if (raw.byteLength > 0) body = raw;
	}
	const eventParams = (event as { params?: { path?: string } }).params;
	const path = `/${eventParams?.path ?? ''}`;
	const upstream = await upstreamFetch(event, path, { method, body });
	const headers = new Headers();
	for (const name of FORWARD_RESPONSE_HEADERS) {
		const value = upstream.headers.get(name);
		if (value) headers.set(name, value);
	}
	const cookies = upstream.headers.getSetCookie?.() ?? [];
	for (const value of cookies) headers.append('set-cookie', value);
	return new Response(upstream.body, { status: upstream.status, headers });
}

export interface JSONResult {
	status: number;
	data: unknown;
	error?: string;
}

export async function fetchUpstreamJSON(event: UpstreamEvent, path: string): Promise<JSONResult> {
	const response = await upstreamFetch(event, path, { method: 'GET' });
	const status = response.status;
	const text = await response.text();
	if (status >= 200 && status < 300) {
		try {
			return { status, data: JSON.parse(text) };
		} catch {
			return { status: 502, data: null, error: 'invalid upstream response' };
		}
	}
	let message = `upstream error (${status})`;
	try {
		const parsed = JSON.parse(text) as { error?: string };
		if (parsed.error) message = parsed.error;
	} catch {
		// ignore malformed error body
	}
	return { status, data: null, error: message };
}
