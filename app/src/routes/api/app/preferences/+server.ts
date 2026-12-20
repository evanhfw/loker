import type { RequestHandler } from './$types';
import { clientFromEvent } from '#lib/server/go';
import { jsonResponse } from '#lib/server/respond';

export const PATCH: RequestHandler = async (event) => {
	let body: unknown;
	try {
		body = await event.request.json();
	} catch {
		return jsonResponse({ error: 'Invalid request body.' }, 400);
	}
	const client = clientFromEvent(event);
	const result = await client.json<unknown>('PATCH', '/v1/me/preferences', {
		body,
		csrf: true,
	});
	if (!result.ok) return jsonResponse({ error: result.error }, result.status);
	return jsonResponse(result.data);
};
