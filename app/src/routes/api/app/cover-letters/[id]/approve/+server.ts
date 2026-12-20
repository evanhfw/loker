import type { RequestHandler } from './$types';
import { forwardJson, validCoverLetterId } from '#lib/server/forward';
import { jsonResponse } from '#lib/server/respond';

export const POST: RequestHandler = async (event) => {
	const id = event.params.id ?? '';
	if (!validCoverLetterId(id)) return jsonResponse({ error: 'Invalid cover letter id.' }, 400);
	let body: unknown = {};
	const text = await event.request.text().catch(() => '');
	if (text.trim()) {
		try {
			body = JSON.parse(text);
		} catch {
			return jsonResponse({ error: 'Invalid request body.' }, 400);
		}
	}
	return forwardJson(
		event,
		'POST',
		`/v1/me/cover-letters/${encodeURIComponent(id)}/approve`,
		{ body, csrf: true },
	);
};
