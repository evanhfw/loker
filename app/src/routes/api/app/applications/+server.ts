import type { RequestHandler } from './$types';
import { proxyJson, readJsonBody } from '#lib/server/proxy';

const STAGES = new Set([
	'saved',
	'resume_ready',
	'applied',
	'interview',
	'offer',
	'rejected',
	'withdrawn',
]);

export const GET: RequestHandler = (event) => {
	const params = new URLSearchParams({ limit: '100' });
	const stage = event.url.searchParams.get('stage');
	if (stage && STAGES.has(stage)) params.set('stage', stage);
	return proxyJson(event, 'GET', `/v1/me/applications?${params.toString()}`);
};

export const POST: RequestHandler = async (event) => {
	const parsed = await readJsonBody(event);
	if (!parsed.ok) return parsed.response;
	return proxyJson(event, 'POST', '/v1/me/applications', { body: parsed.body, csrf: true });
};
