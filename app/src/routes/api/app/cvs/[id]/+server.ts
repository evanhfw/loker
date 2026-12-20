import type { RequestHandler } from './$types';
import { clientFromEvent } from '#lib/server/go';
import { jsonResponse } from '#lib/server/respond';

export const DELETE: RequestHandler = async (event) => {
	const id = event.params.id ?? '';
	if (!/^[0-9a-fA-F-]{36}$/.test(id)) {
		return jsonResponse({ error: 'Invalid CV id.' }, 400);
	}
	const version = event.url.searchParams.get('version');
	const query = version && /^\d+$/.test(version) ? `?version=${version}` : '';
	const client = clientFromEvent(event);
	let response: Response;
	try {
		response = await client.request(
			'DELETE',
			`/v1/me/cvs/${encodeURIComponent(id)}${query}`,
			{ csrf: true },
		);
	} catch {
		return jsonResponse({ error: 'Could not remove CV. Try again.' }, 503);
	}
	if (response.status === 204) {
		return new Response(null, { status: 204, headers: { 'cache-control': 'no-store' } });
	}
	let payload: unknown = null;
	const text = await response.text().catch(() => '');
	if (text) {
		try {
			payload = JSON.parse(text);
		} catch {
			payload = null;
		}
	}
	const message =
		payload && typeof payload === 'object' && 'error' in payload && typeof payload.error === 'string'
			? payload.error
			: 'Could not remove CV. Try again.';
	return jsonResponse({ error: message }, response.status);
};
