import type { RequestHandler } from './$types';
import { clientFromEvent } from '#lib/server/go';
import { jsonResponse } from '#lib/server/respond';

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const STATUSES: Record<string, true> = {
	pending: true,
	approved: true,
	rejected: true,
};

export const GET: RequestHandler = async (event) => {
	const statusRaw = event.url.searchParams.get('status') ?? 'pending';
	const status = STATUSES[statusRaw] ? statusRaw : 'pending';
	const rawScope = event.url.searchParams.get('scope');
	let query = `status=${status}&limit=100`;
	if (rawScope !== null && rawScope !== '') {
		const scope = rawScope.trim().toLowerCase();
		if (scope !== 'profile' && !UUID_RE.test(scope)) {
			return jsonResponse({ error: 'Choose a valid profile or CV scope.' }, 400);
		}
		query += `&scope=${encodeURIComponent(scope)}`;
	}
	const client = clientFromEvent(event);
	const result = await client.json<unknown>(
		'GET',
		`/v1/me/bank-profile/proposals?${query}`,
	);
	if (!result.ok) return jsonResponse({ error: result.error }, result.status);
	return jsonResponse(result.data);
};
