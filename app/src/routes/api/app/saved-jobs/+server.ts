import type { RequestHandler } from './$types';
import { proxyJson, readJsonBody } from '#lib/server/proxy';

export const GET: RequestHandler = (event) =>
	proxyJson(event, 'GET', '/v1/me/saved-jobs?limit=100');

export const POST: RequestHandler = async (event) => {
	const parsed = await readJsonBody(event);
	if (!parsed.ok) return parsed.response;
	return proxyJson(event, 'POST', '/v1/me/saved-jobs', { body: parsed.body, csrf: true });
};
