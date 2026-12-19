import type { RequestHandler } from './$types';
import { jsonResponse } from '#lib/server/respond';
import { proxyDelete, proxyJson, readJsonBody } from '#lib/server/proxy';

function jobKey(event: Parameters<RequestHandler>[0]): string | null {
	const key = event.params.jobKey ?? '';
	return /^[1-9]\d{0,18}$/.test(key) ? key : null;
}

export const PATCH: RequestHandler = async (event) => {
	const key = jobKey(event);
	if (!key) return jsonResponse({ error: 'Invalid job key.' }, 400);
	const parsed = await readJsonBody(event);
	if (!parsed.ok) return parsed.response;
	return proxyJson(event, 'PATCH', `/v1/me/saved-jobs/${key}`, {
		body: parsed.body,
		csrf: true,
	});
};

export const DELETE: RequestHandler = (event) => {
	const key = jobKey(event);
	if (!key) return jsonResponse({ error: 'Invalid job key.' }, 400);
	return proxyDelete(event, `/v1/me/saved-jobs/${key}`);
};
