import type { RequestHandler } from './$types';
import { clientFromEvent } from '#lib/server/go';
import { jsonResponse } from '#lib/server/respond';

export const POST: RequestHandler = async (event) => {
	const client = clientFromEvent(event);
	const result = await client.json<unknown>('POST', '/v1/me/onboarding/complete', {
		csrf: true,
	});
	if (!result.ok) return jsonResponse({ error: result.error }, result.status);
	return jsonResponse(result.data);
};
