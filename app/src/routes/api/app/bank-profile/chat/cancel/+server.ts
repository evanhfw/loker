import type { RequestHandler } from './$types';
import { clientFromEvent } from '#lib/server/go';
import { jsonResponse } from '#lib/server/respond';

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export const POST: RequestHandler = async (event) => {
	let body: unknown;
	try {
		body = await event.request.json();
	} catch {
		return jsonResponse({ error: 'Invalid request body.' }, 400);
	}
	let rawScope: unknown = 'profile';
	if (body && typeof body === 'object' && !Array.isArray(body) && 'scope' in body) {
		rawScope = body.scope;
	}
	const scope =
		typeof rawScope === 'string' && (rawScope.trim().toLowerCase() === 'profile' || UUID_RE.test(rawScope.trim()))
			? rawScope.trim().toLowerCase()
			: null;
	if (!scope) return jsonResponse({ error: 'Choose a valid profile or CV scope.' }, 400);
	const client = clientFromEvent(event);
	const result = await client.json<unknown>('POST', '/v1/me/bank-profile/chat/cancel', {
		body: { scope },
		csrf: true,
	});
	if (!result.ok) return jsonResponse({ error: result.error }, result.status);
	return jsonResponse(result.data);
};
