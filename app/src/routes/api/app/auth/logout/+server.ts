import type { RequestHandler } from './$types';
import { clientFromEvent } from '#lib/server/go';
import { jsonResponse } from '#lib/server/respond';

export const POST: RequestHandler = async (event) => {
	const client = clientFromEvent(event);
	const result = await client.json<{ ok: boolean }>('POST', '/v1/auth/logout', { csrf: true });
	if (result.ok) return jsonResponse({ ok: true });
	if (result.status === 401) {
		client.deleteLocalCookie('loker_session');
		client.deleteLocalCookie('loker_csrf');
		return jsonResponse({ ok: true });
	}
	return jsonResponse({ error: result.error ?? 'Could not sign out. Try again.' }, result.status);
};
