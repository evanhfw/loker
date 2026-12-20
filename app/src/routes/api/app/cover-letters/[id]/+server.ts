import type { RequestHandler } from './$types';
import { forwardJson, validCoverLetterId } from '#lib/server/forward';
import { jsonResponse } from '#lib/server/respond';

export const GET: RequestHandler = async (event) => {
	const id = event.params.id ?? '';
	if (!validCoverLetterId(id)) return jsonResponse({ error: 'Invalid cover letter id.' }, 400);
	return forwardJson(event, 'GET', `/v1/me/cover-letters/${encodeURIComponent(id)}`, {
		csrf: false,
	});
};

export const PATCH: RequestHandler = async (event) => {
	const id = event.params.id ?? '';
	if (!validCoverLetterId(id)) return jsonResponse({ error: 'Invalid cover letter id.' }, 400);
	let body: unknown;
	try {
		body = await event.request.json();
	} catch {
		return jsonResponse({ error: 'Invalid request body.' }, 400);
	}
	return forwardJson(event, 'PATCH', `/v1/me/cover-letters/${encodeURIComponent(id)}`, {
		body,
		csrf: true,
	});
};

export const DELETE: RequestHandler = async (event) => {
	const id = event.params.id ?? '';
	if (!validCoverLetterId(id)) return jsonResponse({ error: 'Invalid cover letter id.' }, 400);
	const version = event.url.searchParams.get('version');
	const query = version && /^\d+$/.test(version) ? `?version=${version}` : '';
	return forwardJson(
		event,
		'DELETE',
		`/v1/me/cover-letters/${encodeURIComponent(id)}${query}`,
		{ csrf: true },
	);
};
