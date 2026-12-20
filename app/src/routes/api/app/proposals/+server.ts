import type { RequestHandler } from './$types';
import { clientFromEvent } from '#lib/server/go';
import { jsonResponse } from '#lib/server/respond';

export const GET: RequestHandler = async (event) => {
	const statusRaw = event.url.searchParams.get('status') ?? 'pending';
	const status = ['pending', 'approved', 'rejected'].includes(statusRaw) ? statusRaw : 'pending';
	const client = clientFromEvent(event);
	const result = await client.json<unknown>(
		'GET',
		`/v1/me/fact-proposals?status=${status}&limit=100`,
	);
	if (!result.ok) return jsonResponse({ error: result.error }, result.status);
	return jsonResponse(result.data);
};
