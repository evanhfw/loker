import type { RequestHandler } from './$types';
import { forwardJson, validCoverLetterId } from '#lib/server/forward';
import { jsonResponse } from '#lib/server/respond';

export const GET: RequestHandler = async (event) => {
	const id = event.params.id ?? '';
	if (!validCoverLetterId(id)) return jsonResponse({ error: 'Invalid cover letter id.' }, 400);
	return forwardJson(
		event,
		'GET',
		`/v1/me/cover-letters/${encodeURIComponent(id)}/versions${event.url.search}`,
		{ csrf: false },
	);
};
