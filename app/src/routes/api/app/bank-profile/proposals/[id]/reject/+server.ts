import type { RequestHandler } from './$types';
import { clientFromEvent } from '#lib/server/go';
import { jsonResponse } from '#lib/server/respond';

export const POST: RequestHandler = async (event) => {
	const id = event.params.id ?? '';
	if (!/^[0-9a-fA-F-]{36}$/.test(id)) {
		return jsonResponse({ error: 'Invalid proposal id.' }, 400);
	}
	const client = clientFromEvent(event);
	const result = await client.json<unknown>(
		'POST',
		`/v1/me/bank-profile/proposals/${encodeURIComponent(id)}/reject`,
		{ csrf: true },
	);
	if (!result.ok) return jsonResponse({ error: result.error }, result.status);
	return jsonResponse(result.data);
};
