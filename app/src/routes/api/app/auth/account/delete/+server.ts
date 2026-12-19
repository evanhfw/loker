import type { RequestHandler } from './$types';
import { clientFromEvent } from '#lib/server/go';
import { jsonResponse } from '#lib/server/respond';

export const POST: RequestHandler = async (event) => {
	const client = clientFromEvent(event);
	const result = await client.json<{ status: string }>('POST', '/v1/auth/account/delete', {
		csrf: true,
	});
	if (result.ok) {
		client.deleteLocalCookie('loker_session');
		client.deleteLocalCookie('loker_csrf');
		return jsonResponse({ status: result.data?.status ?? 'pending_deletion' }, 202);
	}
	return jsonResponse(
		{ error: result.error ?? 'Could not request account deletion. Try again.' },
		result.status,
	);
};
