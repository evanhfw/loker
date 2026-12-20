import type { RequestHandler } from './$types';
import { forwardJson } from '#lib/server/forward';
import { jsonResponse } from '#lib/server/respond';

export const GET: RequestHandler = async (event) => {
	const query = event.url.search;
	return forwardJson(event, 'GET', `/v1/me/cover-letters${query}`, { csrf: false });
};

export const POST: RequestHandler = async (event) => {
	let body: unknown;
	try {
		body = await event.request.json();
	} catch {
		return jsonResponse({ error: 'Invalid request body.' }, 400);
	}
	return forwardJson(event, 'POST', '/v1/me/cover-letters', { body, csrf: true });
};
