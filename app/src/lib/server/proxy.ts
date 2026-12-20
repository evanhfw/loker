import type { Cookies } from '@sveltejs/kit';
import { clientFromEvent } from './go';
import { jsonResponse } from './respond';

type ProxyEvent = { request: Request; cookies: Cookies };

export async function readJsonBody(
	event: ProxyEvent,
): Promise<{ ok: true; body: unknown } | { ok: false; response: Response }> {
	try {
		return { ok: true, body: await event.request.json() };
	} catch {
		return { ok: false, response: jsonResponse({ error: 'Invalid request body.' }, 400) };
	}
}

export async function proxyJson(
	event: ProxyEvent,
	method: string,
	path: string,
	options: { body?: unknown; csrf?: boolean } = {},
): Promise<Response> {
	const client = clientFromEvent(event);
	const result = await client.json<unknown>(method, path, options);
	if (!result.ok) return jsonResponse({ error: result.error }, result.status);
	return jsonResponse(result.data);
}

export async function proxyDelete(event: ProxyEvent, path: string): Promise<Response> {
	const client = clientFromEvent(event);
	let response: Response;
	try {
		response = await client.request('DELETE', path, { csrf: true });
	} catch {
		return jsonResponse({ error: 'Could not complete the request. Try again.' }, 503);
	}
	if (response.status === 204) {
		return new Response(null, { status: 204, headers: { 'cache-control': 'no-store' } });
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
	const error =
		payload &&
		typeof payload === 'object' &&
		'error' in payload &&
		typeof payload.error === 'string'
			? payload.error
			: 'Could not complete the request. Try again.';
	return jsonResponse({ error }, response.status);
}
