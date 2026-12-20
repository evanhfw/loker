import type { RequestHandler } from './$types';
import { forwardJson } from '#lib/server/forward';
import { jsonResponse } from '#lib/server/respond';

export const POST: RequestHandler = async (event) => {
	let body: unknown;
	try {
		body = await event.request.json();
	} catch {
		return jsonResponse({ error: 'Invalid request body.' }, 400);
	}
	return forwardJson(event, 'POST', '/v1/me/cover-letters/generate', { body, csrf: true });
};
