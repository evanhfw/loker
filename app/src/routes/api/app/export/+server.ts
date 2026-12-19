import type { RequestHandler } from './$types';
import { clientFromEvent } from '#lib/server/go';
import { jsonResponse } from '#lib/server/respond';

export const GET: RequestHandler = async (event) => {
	const client = clientFromEvent(event);
	try {
		const response = await client.request('GET', '/v1/me/export');
		const text = await response.text();
		if (!response.ok) {
			let message = 'Could not export your data. Try again.';
			try {
				const payload = JSON.parse(text) as { error?: unknown };
				if (typeof payload.error === 'string') message = payload.error;
			} catch {
				// keep generic message
			}
			return jsonResponse({ error: message }, response.status);
		}
		return new Response(text, {
			status: 200,
			headers: {
				'content-type': 'application/json; charset=utf-8',
				'content-disposition': 'attachment; filename="loker-data-export.json"',
				'cache-control': 'no-store',
			},
		});
	} catch {
		return jsonResponse({ error: 'Service unavailable. Try again.' }, 503);
	}
};
