import type { RequestHandler } from './$types';
import { clientFromEvent } from '#lib/server/go';
import { jsonResponse } from '#lib/server/respond';

export const GET: RequestHandler = async (event) => {
	const client = clientFromEvent(event);
	const result = await client.json<unknown>('GET', '/v1/me/cvs?limit=100');
	if (!result.ok) return jsonResponse({ error: result.error }, result.status);
	return jsonResponse(result.data);
};
