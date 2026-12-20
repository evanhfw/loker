import type { RequestHandler } from './$types';
import { jsonResponse } from '#lib/server/respond';
import { proxyDelete, proxyJson, readJsonBody } from '#lib/server/proxy';

const UUID_RE = /^[0-9a-fA-F-]{36}$/;

function appID(event: Parameters<RequestHandler>[0]): string | null {
	const id = event.params.id ?? '';
	return UUID_RE.test(id) ? id : null;
}

export const GET: RequestHandler = (event) => {
	const id = appID(event);
	if (!id) return jsonResponse({ error: 'Invalid application id.' }, 400);
	return proxyJson(event, 'GET', `/v1/me/applications/${id}`);
};

export const PATCH: RequestHandler = async (event) => {
	const id = appID(event);
	if (!id) return jsonResponse({ error: 'Invalid application id.' }, 400);
	const parsed = await readJsonBody(event);
	if (!parsed.ok) return parsed.response;
	return proxyJson(event, 'PATCH', `/v1/me/applications/${id}`, {
		body: parsed.body,
		csrf: true,
	});
};

export const DELETE: RequestHandler = (event) => {
	const id = appID(event);
	if (!id) return jsonResponse({ error: 'Invalid application id.' }, 400);
	return proxyDelete(event, `/v1/me/applications/${id}`);
};
