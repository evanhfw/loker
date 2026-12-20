import type { RequestHandler } from './$types';
import { clientFromEvent, userFacingError } from '#lib/server/go';
import { jsonResponse } from '#lib/server/respond';

export const GET: RequestHandler = async (event) => {
	const client = clientFromEvent(event);
	let upstream: Response;
	try {
		upstream = await client.request('GET', '/v1/me/export');
	} catch {
		return jsonResponse({ error: 'Could not export your data. Try again.' }, 503);
	}
	if (!upstream.ok) {
		let payload: unknown = null;
		const text = await upstream.text().catch(() => '');
		if (text) {
			try {
				payload = JSON.parse(text);
			} catch {
				payload = null;
			}
		}
		return jsonResponse(
			{ error: userFacingError(upstream.status, payload) },
			upstream.status,
		);
	}
	const body = await upstream.text();
	return new Response(body, {
		status: 200,
		headers: {
			'content-type': 'application/json; charset=utf-8',
			'content-disposition': 'attachment; filename="loker-export.json"',
			'cache-control': 'no-store',
		},
	});
};
