import type { RequestHandler } from './$types';
import { jsonResponse } from '#lib/server/respond';
import { proxyJson } from '#lib/server/proxy';

const UUID_RE = /^[0-9a-fA-F-]{36}$/;

export const GET: RequestHandler = (event) => {
	const id = event.params.id ?? '';
	if (!UUID_RE.test(id)) return jsonResponse({ error: 'Invalid application id.' }, 400);
	const limit = event.url.searchParams.get('limit');
	const query = limit && /^\d+$/.test(limit) ? `?limit=${limit}` : '?limit=100';
	return proxyJson(event, 'GET', `/v1/me/applications/${id}/events${query}`);
};
